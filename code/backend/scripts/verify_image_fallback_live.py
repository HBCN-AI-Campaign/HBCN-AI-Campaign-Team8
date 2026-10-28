"""Bounded first-page live Qwen + field SDK probe; zero OCR network calls.

Inputs are a previously authorized PDF and its matching result-cache receipt.
The receipt supplies OCR evidence EXCERPTS, not full-page OCR. Gold expectations
are read only for scoring and are never included in model payloads. All outputs,
including an isolated SQLite database, must be outside the repository.
"""
import argparse
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.database import Base
from app.assistant_business import run_business_analysis
from app.assistant_readiness import runtime_readiness
from app.config import settings
from app.business_review.parsing_refresh import apply_document
from app.parsing.config import APPROVED_SEMANTIC_MODEL, APPROVED_VISION_MODEL, ParserSettings
from app.parsing.contracts import Block
from app.parsing.normalization import field_equivalent, normalize_choice
from app.parsing.pipeline import ParsingPipeline
from app.parsing.preprocess import prepare
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.registry import FIELDS


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class EvidenceReplay:
    def __init__(self, blocks):
        self.blocks = blocks
        self.pages_replayed = 0

    def analyze(self, page):
        self.pages_replayed += 1
        return deepcopy(self.blocks)


class RecordedModel:
    def __init__(self, provider, directory):
        self.provider, self.directory, self.calls = provider, directory, []

    def extract(self, pages, type_code, specs, *, visual):
        if not visual and not any(p.blocks for p in pages):
            return []
        event = dict(model=self.provider.cfg.vision_model if visual else self.provider.cfg.semantic_model,
                     visual=visual, pages=[p.number for p in pages], status='started',
                     ocr_blocks_by_page={str(p.number): len(p.blocks) for p in pages},
                     image_hashes={str(p.number): hashlib.sha256(p.image).hexdigest() for p in pages} if visual else {})
        self.calls.append(event)
        write(self.directory/'model-calls.json', self.calls)
        started = time.monotonic()
        try:
            result = self.provider.extract(pages, type_code, specs, visual=visual)
            event.update(status='completed', usage=self.provider.last_usage)
            write(self.directory/('vision-output.json' if visual else 'text-output.json'), result)
            return result
        except Exception as exc:
            event.update(status='failed', exception_type=type(exc).__name__,
                         diagnostic=self.provider.last_error)
            raise
        finally:
            event['seconds'] = round(time.monotonic()-started, 3)
            write(self.directory/'model-calls.json', self.calls)


def persist(parsed, resolution, path):
    engine = create_engine('sqlite:///'+path.as_posix())
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            actor = models.User(username='parser-live-probe', display_name='脚本验收（非人工确认）',
                                hashed_password='login-disabled', role=models.Role.OPERATOR)
            task = models.ReviewTask(task_code='LOCAL-VISION-PROBE', borrower='isolated test', drawdown_currency='CNY')
            doc = models.Document(task=task, doc_code=parsed['doc_code'],
                type_code=models.DocumentType(parsed['type_code']), pdf_file=parsed['pdf_file'],
                fields={'_parsing': {'source_sha256': parsed['source_sha256'], 'fields': {}}}, field_sources={})
            db.add_all([actor, task]); db.flush()
            apply_document(doc, parsed, actor_id=actor.id, resolution=resolution)
            db.commit(); identity = doc.id
        with Session(engine) as db:
            doc = db.get(models.Document, identity)
            return deepcopy(dict(fields=doc.fields, field_sources=doc.field_sources))
    finally:
        engine.dispose()


async def ready():
    async with httpx.AsyncClient(timeout=10) as client:
        return await runtime_readiness(client, settings.ASSISTANT_RUNTIME_URL, settings.ASSISTANT_RUNTIME_TOKEN)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--ocr-receipt', required=True)
    parser.add_argument('--gold', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--live', action='store_true', required=True)
    args = parser.parse_args()
    logging.getLogger('httpx').setLevel(logging.WARNING)
    output = Path(args.output).resolve()
    repo = Path(__file__).resolve().parents[3]
    if output.is_relative_to(repo):
        raise ValueError('LIVE_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY')
    output.mkdir(parents=True, exist_ok=True)
    # A repeated command cannot silently spend another round of calls.
    with (output/'attempt-started.json').open('x', encoding='utf-8') as handle:
        json.dump({'started_at': datetime.now(timezone.utc).isoformat()}, handle)
    source, receipt_path = Path(args.source), Path(args.ocr_receipt)
    receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
    if receipt['digest'] != file_sha(source):
        raise ValueError('OCR_RECEIPT_SOURCE_HASH_MISMATCH')
    if json.loads(Path(args.gold).read_text(encoding='utf-8')).get('source_sha256') != file_sha(source):
        raise ValueError('GOLD_SOURCE_HASH_MISMATCH')
    type_code = receipt['document']['type_code']
    by_id = {}
    for field in receipt['document']['fields']:
        for candidate in field.get('candidates') or []:
            for evidence in candidate.get('evidence') or []:
                if (evidence.get('page') == 1 and evidence.get('block_id')
                        and evidence.get('method') in {'textin_sdk', 'paddle_http'}):
                    identity = evidence['block_id']
                    if identity in by_id and by_id[identity] != evidence:
                        raise ValueError('INCONSISTENT_CACHED_OCR_BLOCK')
                    by_id[identity] = deepcopy(evidence)
    blocks = [Block(id=e['block_id'], text=e['text'], bbox=e.get('bbox'),
                    score=e.get('score'), method=e['method']) for e in by_id.values()]
    if not blocks:
        raise ValueError('NO_PAGE_ONE_OCR_EVIDENCE_IN_RECEIPT')
    cfg = ParserSettings(vision_image_enabled=True, semantic_model=APPROVED_SEMANTIC_MODEL,
        vision_model=APPROVED_VISION_MODEL, result_cache_enabled=False,
        regional_retry_pages=0, visual_correction_fields=0, max_structure_calls=0, max_terms_calls=0)
    if not cfg.vision_base_url or not cfg.vision_api_key.get_secret_value():
        raise ValueError('VISION_CONFIG_MISSING')
    readiness = asyncio.run(ready())
    if not readiness.get('ready') or readiness.get('model') != APPROVED_SEMANTIC_MODEL:
        write(output/'readiness.json', readiness)
        raise ValueError('APPROVED_FIELD_SDK_NOT_READY')
    page = prepare(source, cfg)[0]
    image_path = output/'input-page1.png'
    image_path.write_bytes(page.image)
    paths = ['app/parsing/pipeline.py', 'app/parsing/providers.py', 'app/parsing/visual_correction.py',
             'app/assistant_business.py', '../assistant-runtime/src/index.ts']
    report = dict(started_at=datetime.now(timezone.utc).isoformat(),
        head=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        code_hashes={p: file_sha(Path(p)) for p in paths},
        source_sha256=file_sha(source), image_sha256=file_sha(image_path),
        ocr_receipt_sha256=file_sha(receipt_path), gold_sha256=file_sha(Path(args.gold)),
        scope='Authorized Set8 PDF page 1; cache OCR excerpts versus deliberately empty OCR; real model/SDK; isolated DB; no browser',
        ocr_live_calls=0, ocr_pages_uploaded=0, cached_ocr_excerpt_blocks=len(blocks),
        live_test_process_image_enabled=True, runtime_readiness=readiness, cases={})
    write(output/'ocr-excerpts.json', list(by_id.values()))
    write(output/'report.json', report)
    for case, case_blocks in [('cached_excerpts', blocks), ('empty_ocr', [])]:
        folder = output/case; folder.mkdir()
        ocr = EvidenceReplay(case_blocks)
        sdk_events = []
        def sdk(operation, payload):
            event = dict(operation=operation, item_count=len(payload['items']), status='started')
            sdk_events.append(event); write(folder/'sdk-calls.json', sdk_events)
            write(folder/'sdk-payload.json', payload)
            started = time.monotonic()
            response = run_business_analysis(operation, payload)
            event.update(seconds=round(time.monotonic()-started, 3),
                         status='partial_error' if response.get('error') else 'completed',
                         error=response.get('error'), model_trace=response.get('model_trace'))
            write(folder/'sdk-response.json', response); write(folder/'sdk-calls.json', sdk_events)
            return response
        provider = OpenAICompatibleVisionProvider(cfg)
        model = RecordedModel(provider, folder)
        started = time.monotonic()
        try:
            result = ParsingPipeline(cfg, ocr=ocr, semantic=model, business_runner=sdk).parse([
                dict(path=image_path, filename=receipt['document']['source_filename'], type_code=type_code,
                     pdf_url=image_path.as_posix())], run_id='local-live-'+case)
            write(folder/'parse-result.json', result)
            persisted = persist(result['documents'][0], result['field_resolution'], folder/'isolated.db')
            write(folder/'persisted.json', persisted)
            # The expected values never enter a provider or SDK request.
            gold = json.loads(Path(args.gold).read_text(encoding='utf-8'))['expected']
            fields = {f['key']: f for f in result['documents'][0]['fields']}
            specs = {s['key']: s for s in FIELDS[type_code]}
            checks = {}
            for key, expected in gold.items():
                field = fields[key]; actual = field.get('value')
                comparable = actual
                if actual is not None and specs[key].get('choices'):
                    try: comparable = normalize_choice(actual, specs[key])
                    except (ValueError, TypeError): pass
                refs = field.get('evidence_refs') or []
                checks[key] = dict(expected=expected, actual=actual,
                    correct=(actual is None if expected is None else actual is not None and field_equivalent(comparable, expected, specs[key])),
                    persisted=key in persisted['fields'] and persisted['fields'][key] == actual,
                    verification_status=field.get('verification_status'),
                    ai_resolution_applied=bool(field.get('ai_resolution_applied')),
                    evidence_pages=sorted({ref['page'] for ref in refs if type(ref.get('page')) is int}),
                    location_status=field.get('location_status'), source=field.get('source'))
            summary = dict(seconds=round(time.monotonic()-started, 3), model_calls=model.calls,
                           sdk_calls=sdk_events, ocr_live_calls=0, ocr_pages_replayed=ocr.pages_replayed,
                           checks=checks, field_resolution_errors=result['field_resolution']['errors'])
            summary['passed'] = (all(c['correct'] and c['persisted'] and c['ai_resolution_applied'] for c in checks.values())
                                 and not summary['field_resolution_errors'])
            report['cases'][case] = summary
            write(output/'report.json', report)
            print(json.dumps(dict(case=case, passed=summary['passed'],
                correct=sum(c['correct'] for c in checks.values()), checks=len(checks),
                sdk_errors=len(summary['field_resolution_errors'])), ensure_ascii=False), flush=True)
        finally:
            provider.close()
    report['code_unchanged_during_run'] = all(file_sha(Path(p)) == sha for p, sha in report['code_hashes'].items())
    report['gold_unchanged_during_run'] = file_sha(Path(args.gold)) == report['gold_sha256']
    report['finished_at'] = datetime.now(timezone.utc).isoformat()
    write(output/'report.json', report)


if __name__ == '__main__':
    main()
