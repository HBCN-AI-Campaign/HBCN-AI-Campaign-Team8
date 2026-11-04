"""Small private, serial API probe. Default prepares only; --execute spends tokens.

Uses production visual provider and field-resolution prompt/DTO seam; direct
semantic HTTP is deliberately NOT an OpenCode SDK orchestration acceptance.
No OCR, DB, website, queue, gold labels, or whole-batch parser entry point.
"""
import argparse
import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.parsing.config import ParserSettings, APPROVED_VISION_MODEL, APPROVED_SEMANTIC_MODEL
from app.parsing.contracts import Block, Page, validate_field_resolution
from app.parsing.pipeline import validate_candidate
from app.parsing.providers import OpenAICompatibleVisionProvider, SYSTEM_PROMPT
from app.parsing.regional import upscale_page
from app.parsing.registry import FIELDS

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / 'docs/integration/evidence/set8-ui-20261102'
CASES = {'rate': ('SRC012', 'DRAWDOWN_INSTRUCTION', 'interest_rate', [2, 1, 3]),
         'words': ('SRC013', 'PAYMENT_INSTRUCTION', 'amount_in_words', [1])}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    # Never overwrite a previous inference or someone else's prepared inputs.
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def semantic_instructions():
    from app.assistant_business import _business_instructions
    return _business_instructions('field_resolution')


def bind_identity(case):
    """Pre-submit caches may have blank doc_code; bind only by unique source SHA.

    Read no final field values into the request and never alter the old plan.
    """
    if case.get('doc_code'):return case
    meta=read(EVIDENCE/'final-parse-metadata.json')
    receipt_path=Path(meta['private_receipt']);receipt=read(receipt_path)
    matches=[d for d in receipt.get('documents',[]) if d.get('source_sha256')==case['source_sha256']
             and d.get('type_code')==case['type_code'] and d.get('doc_code')]
    if len(matches)!=1:raise ValueError('SOURCE_IDENTITY_NOT_UNIQUE')
    return {**deepcopy(case),'doc_code':matches[0]['doc_code'],
        'identity_binding':dict(method='unique_source_sha256_and_type',source_sha256=case['source_sha256'],
            doc_code=matches[0]['doc_code'],receipt_sha256=sha(receipt_path.read_bytes()))}


def prepare(folder, input_manifest=None):
    """Read only source metadata + actual pre-SDK receipts, never evaluator labels."""
    folder = Path(folder)
    plan_file = folder / 'plan.private.json'
    if plan_file.exists():
        plan = read(plan_file)
        if input_manifest and plan.get('input_manifest_sha256')!=sha(Path(input_manifest).read_bytes()):
            raise ValueError('INPUT_MANIFEST_CHANGED_USE_NEW_FOLDER')
        for case in plan['cases'].values():
            for views in case['views'].values():
                for part in views:
                    if sha((folder / part['image_file']).read_bytes()) != part['image_sha256']:
                        raise ValueError('PREPARED_IMAGE_CHANGED')
        return plan
    manifest=read(input_manifest) if input_manifest else None
    sources = {s['source_id']: s for s in read(EVIDENCE / 'source-verification.json')['sources']}
    receipts = {s['source_id']: s for s in read(EVIDENCE / 'current-parse-receipt-summary.json')['documents']}
    folder.mkdir(parents=True, exist_ok=True)
    plan = dict(version='parse-bad-case-pair/1', created_at=datetime.now(timezone.utc).isoformat(),
        comparison='Same model/prompt/OCR/field/context-page order; only focal page image scale differs',
        visual_prompt_sha256=sha(SYSTEM_PROMPT.encode()), semantic_prompt_sha256=sha(semantic_instructions().encode()),
        models=dict(vision=APPROVED_VISION_MODEL, semantic=APPROVED_SEMANTIC_MODEL),
        source_code={str(p.relative_to(ROOT)): sha(p.read_bytes()) for p in [
            ROOT / 'code/backend/app/parsing/providers.py', ROOT / 'code/backend/app/parsing/pipeline.py',
            ROOT / 'code/backend/app/parsing/registry.py', ROOT / 'code/backend/app/assistant_business.py',
            ROOT / 'code/backend/scripts/parse_bad_case_pair.py']}, cases={})
    if manifest:plan['input_manifest_sha256']=sha(Path(input_manifest).read_bytes())
    for name, (source_id, kind, key, numbers) in CASES.items():
        source = sources[source_id]; original = Path(source['path'])
        if sha(original.read_bytes()) != source['actual_sha256']:
            raise ValueError('SOURCE_HASH_CHANGED')
        cache_file = Path(receipts[source_id]['receipt_file']); cache = read(cache_file)
        doc = cache['document']
        if doc['source_sha256'] != source['actual_sha256'] or cache.get('run_id') != read(EVIDENCE / 'current-parse-receipt-summary.json')['run_id']:
            raise ValueError('RECEIPT_SOURCE_MISMATCH')
        field = next(f for f in doc['fields'] if f['key'] == key)
        spec = deepcopy(next(s for s in FIELDS[kind] if s['key'] == key))
        # Reconstruct actual OCR from receipt evidence, no new OCR calls. This
        # may be a subset of original OCR; record that limitation explicitly.
        blocks = {}
        for f in doc['fields']:
            for candidate in f.get('candidates', []):
                for e in candidate.get('evidence', []):
                    if e.get('block_id') and e.get('method') in {'textin_sdk', 'paddle_http', 'pdf_text'}:
                        blocks[e['block_id']] = deepcopy(e)
        case = dict(doc_code=doc['doc_code'], type_code=kind, key=key, definition=spec,
            source_sha256=doc['source_sha256'], receipt_sha256=sha(cache_file.read_bytes()),
            field=deepcopy(field), ocr_scope='Deduplicated actual OCR evidence across cached fields; may omit unreferenced blocks',
            field_definition_sha256=sha(encoded(spec)), views={})
        case=bind_identity(case)
        pages = []
        if manifest:
            from PIL import Image
            source_case=next(c for c in manifest['cases'] if c['source_id']==source_id)
            if source_case['source_sha256']!=doc['source_sha256']:raise ValueError('MANIFEST_SOURCE_MISMATCH')
            case['ocr_scope']=manifest['ocr_note'];case['raw_ocr_files']=[]
            for number in numbers:
                part=next(p for p in source_case['pages'] if p['page']==number)
                image=Path(part['image']).read_bytes();ocr_bytes=Path(part['ocr']).read_bytes()
                if sha(image)!=part['sha256'] or sha(ocr_bytes)!=part['ocr_sha256']:raise ValueError('MANIFEST_FILE_HASH_MISMATCH')
                with Image.open(BytesIO(image)) as im:
                    if im.size!=(part['width'],part['height']):raise ValueError('MANIFEST_IMAGE_DIMENSION_MISMATCH')
                raw_blocks=json.loads(ocr_bytes)
                page=Page(number,part['width'],part['height'],image,[Block(**b) for b in raw_blocks])
                pages.append(page)
                case['raw_ocr_files'].append(dict(page=number,sha256=sha(ocr_bytes)))
        else:
            import pypdfium2 as pdfium
            with pdfium.PdfDocument(original) as pdf:
                for number in numbers:
                    handle = pdf[number-1]; bitmap = handle.render(scale=2)
                    try:
                        im = bitmap.to_pil(); buf = BytesIO(); im.save(buf, format='PNG')
                        page = Page(number, im.width, im.height, buf.getvalue())
                    finally:
                        bitmap.close(); handle.close()
                    page.blocks = [Block(e['block_id'], e['text'], e.get('bbox'), e.get('score'), e['method'])
                                   for e in blocks.values() if e['page'] == number]
                    pages.append(page)
        for variant in ('baseline', 'enlarged'):
            views = []
            for index, page in enumerate(pages):
                view = page
                if variant == 'enlarged' and index == 0:
                    result = upscale_page(page, 16_000_000)
                    if result is None:raise ValueError('NO_ENLARGEMENT_POSSIBLE')
                    view = result[0]; view.blocks = deepcopy(page.blocks)
                image_file = f'{name}-{variant}-p{page.number}.png'
                (folder / image_file).write_bytes(view.image)
                views.append(dict(page=view.number, width=view.width, height=view.height,
                    image_file=image_file, image_sha256=sha(view.image),
                    blocks=[dict(id=b.id, text=b.text, bbox=b.bbox, score=b.score, method=b.method) for b in view.blocks]))
            case['views'][variant] = views
        plan['cases'][name] = case
    save(plan_file, plan)
    return plan


def pages_from(case, variant, folder):
    return [Page(v['page'], v['width'], v['height'], (Path(folder) / v['image_file']).read_bytes(),
        [Block(b['id'], b['text'], b['bbox'], b['score'], b['method']) for b in v['blocks']])
        for v in case['views'][variant]]


def estimate(usage, model, hour=None):
    """CNY public reference, never a tenant invoice. DST-free Beijing hours."""
    if not usage or 'prompt_tokens' not in usage or 'completion_tokens' not in usage:return None
    cached = usage.get('cached_input_tokens', 0)
    inputs = usage['prompt_tokens']; outputs = usage['completion_tokens']
    if model == APPROVED_VISION_MODEL:input_price, output_price, cache_price = .8, 2.7, .1
    else:
        hour = (datetime.now(timezone.utc).hour + 8) % 24 if hour is None else hour
        input_price, output_price, cache_price = (2, 8, .2) if 8 <= hour < 22 else (1, 4, .1)
    return dict(estimated_cny=((inputs-cached)*input_price+cached*cache_price+outputs*output_price)/1_000_000,
        basis='AGENTS.md public CNY / million tokens; actual tenant billing unknown',
        prices=dict(input=input_price, output=output_price, cached_input=cache_price),
        cache_usage_known='cached_input_tokens' in usage)


class RecordedClient:
    """Trace the actual production provider request without retaining auth headers."""
    def __init__(self, client):self.client=client; self.calls=[]

    def post(self, url, **kwargs):
        body = kwargs['json']; snapshot = deepcopy(body)
        for message in snapshot['messages']:
            if not isinstance(message['content'], list):continue
            for part in message['content']:
                if part.get('type') == 'image_url':
                    raw = base64.b64decode(part['image_url']['url'].split(',', 1)[1])
                    part['image_url'] = dict(image_sha256=sha(raw), bytes=len(raw))
        call = dict(request_sha256=sha(encoded(body)), request=snapshot)
        self.calls.append(call); started = time.perf_counter()
        try:
            response = self.client.post(url, **kwargs)
            call.update(http_status=response.status_code, request_id=response.headers.get('x-request-id'),
                        http_body_nonempty=bool(response.content.strip()))
            try:
                payload = response.json(); call.update(served_model=payload.get('model'), response_id=payload.get('id'),
                    finish_reason=(payload.get('choices') or [{}])[0].get('finish_reason'),
                    content_nonempty=bool(str(((payload.get('choices') or [{}])[0].get('message') or {}).get('content') or '').strip()),
                    usage_raw=payload.get('usage'))
            except (ValueError, TypeError, IndexError):pass
            return response
        finally:call['seconds']=time.perf_counter()-started


def semantic_payload(case, candidates):
    # Isolated production DTO seam; no other amount/date/company values supplied.
    case=bind_identity(case)
    field = dict(key=case['key'],label=case['definition']['label'],data_type=case['definition']['data_type'],
                 value=None,effective_value=None,candidates=deepcopy(candidates))
    field.update(status='needs_review',issues=[],value_origin='unknown')
    document=dict(doc_code=case['doc_code'],type_code=case['type_code'],source_sha256=case['source_sha256'],fields=[field])
    # Let the real production builder supply field_evidence_instruction and
    # spreadsheet source_context. Its injected runner cannot contact a service.
    # Only the requested item/field survives into this diagnostic request.
    from app.parsing.pipeline import resolve_parse_fields
    captured=[]
    def capture(operation,payload):
        captured.append(deepcopy(payload));return dict(items=[],model_trace=[],error=None)
    resolve_parse_fields(dict(documents=[document]),runner=capture)
    if len(captured)!=1:raise ValueError('PRODUCTION_PAYLOAD_NOT_BUILT')
    payload=captured[0]
    payload['items']=[dict(id=f"{case['doc_code']}:{case['key']}",definition=case['definition'],current_value=None,gaps=[])]
    payload['documents']=[document]
    return payload


def run_layer(provider, recorder, case, views, layer, candidates=None):
    if layer=='semantic':case=bind_identity(case)
    started = time.perf_counter(); first = len(recorder.calls)
    provider.last_usage=None;provider.last_error=None
    result = dict(status='failed', layer=layer, model=APPROVED_VISION_MODEL if layer=='vision' else APPROVED_SEMANTIC_MODEL)
    try:
        if layer == 'vision':
            raw = provider.extract(views, case['type_code'], [case['definition']], visual=True)
            selected = [c for c in raw if isinstance(c, dict) and c.get('key') == case['key']]
            result['raw_fields'] = raw
            if not selected:raise ValueError('TARGET_FIELD_NOT_RETURNED')
            result['candidates'] = [validate_candidate(c,case['definition'],views,'vision') for c in selected]
            result.update(status='returned', target_returned=True, value_nonempty=any(c.get('value') not in (None,'',[]) for c in selected))
        else:
            from app.assistant_business import _normalize
            payload = semantic_payload(case, candidates)
            answer = provider._complete(semantic_instructions(),[dict(type='text',text=encoded(payload).decode())],4000,visual=False)
            normalized = _normalize('field_resolution',payload,answer,[])
            result['normalized'] = normalized
            if normalized.get('error'):raise ValueError('FIELD_DTO_INVALID')
            item = validate_field_resolution(normalized['items'][0],case['definition'],case['doc_code'])
            result.update(status='returned', item=item, target_returned=True, value_nonempty=item['value'] not in (None,'',[]))
    except Exception as exc:
        # No exception message: http errors/config errors may include credentials.
        result.update(error_type=type(exc).__name__, provider_error=deepcopy(provider.last_error))
    result.update(seconds=time.perf_counter()-started, usage=deepcopy(provider.last_usage),
        public_price_estimate=estimate(provider.last_usage,result['model']), requests=deepcopy(recorder.calls[first:]))
    return result


def run_sdk_layer(case, candidates, runtime_url):
    """Actual existing SDK adapter, selectable separately from direct HTTP seam."""
    case=bind_identity(case)
    from app import assistant_business
    from app.config import Settings
    if not runtime_url:raise ValueError('SDK_REQUIRES_EXPLICIT_RUNTIME_URL')
    # No call to an implicit default runtime (e.g. another local 8090 instance).
    assistant_business.settings=Settings()
    assistant_business.settings.ASSISTANT_RUNTIME_URL=runtime_url
    started=time.perf_counter();result=dict(layer='semantic',transport='production_opencode_sdk',model=APPROVED_SEMANTIC_MODEL,status='failed')
    payload=semantic_payload(case,candidates)
    result.update(payload_sha256=sha(encoded(payload)),payload=payload,identity_binding=case.get('identity_binding'))
    try:
        # Runtime accepts model overrides only for rule_review. Field resolution
        # uses the running instance default; verify actual model_trace afterwards.
        response=assistant_business.run_business_analysis('field_resolution',payload)
        result['sdk_result']=response
        if response.get('error'):raise ValueError('SDK_ERROR')
        if len(response.get('items',[]))!=1:raise ValueError('SDK_ITEM_MISSING')
        item=validate_field_resolution(response['items'][0],case['definition'],case['doc_code'])
        result.update(status='returned',item=item,target_returned=True,value_nonempty=item['value'] not in (None,'',[]))
    except Exception as exc:result['error_type']=type(exc).__name__
    trace=result.get('sdk_result',{}).get('model_trace',[])
    calls=[t for t in trace if t.get('model') and isinstance(t.get('tokens'),dict)]
    # OpenCode 2.0.32 session/usage maps output to visibleOutputTokens and
    # reasoning to reasoningTokens; its own calculateCost adds the two. Direct
    # HTTP completion_tokens is already a total and must not be adjusted here.
    usage=dict(prompt_tokens=0,completion_tokens=0,cached_input_tokens=0,
               visible_output_tokens=0,reasoning_tokens=0) if calls else None
    for call in calls:
        tokens=call['tokens'];usage['prompt_tokens']+=tokens.get('input',0)+(tokens.get('cache') or {}).get('read',0)
        visible=tokens.get('output',0);reasoning=tokens.get('reasoning',0)
        usage['visible_output_tokens']+=visible
        usage['reasoning_tokens']+=reasoning
        usage['completion_tokens']+=visible+reasoning
        usage['cached_input_tokens']+=(tokens.get('cache') or {}).get('read',0)
    result.update(seconds=time.perf_counter()-started,usage=usage,public_price_estimate=estimate(usage,APPROVED_SEMANTIC_MODEL),
        actual_models=sorted({t['model'] for t in trace if t.get('model')}),sdk_model_event_count=len(calls),
        token_usage_basis='OpenCode 2.0.32: output=visibleOutputTokens; completion=output+reasoning; actual tenant billing unknown')
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True,help='Private output folder outside Git; plan is reused, results never overwritten')
    parser.add_argument('--execute',action='store_true',help='Explicitly permit real direct API calls; QA only, serial')
    parser.add_argument('--layer',choices=['vision','semantic','both'],default='vision')
    parser.add_argument('--case',choices=['rate','words','all'],default='all')
    parser.add_argument('--variant',choices=['baseline','enlarged','both'],default='both')
    parser.add_argument('--reuse-vision',type=Path,help='Previous runner vision result, instead of repeating Qwen')
    parser.add_argument('--reuse-receipt-vision',action='store_true',help='Semantic only: use actual cached pre-SDK vision candidates')
    parser.add_argument('--input-manifest',type=Path,help='QA frozen PNG/raw OCR manifest; same OCR for both variants')
    parser.add_argument('--semantic-transport',choices=['direct','sdk'],default='direct')
    parser.add_argument('--runtime-url',help='Required explicit SDK instance URL when --semantic-transport sdk; never use an implicit 8090')
    parser.add_argument('--resume-sdk',action='store_true',help='Append SDK-only transport retry against an immutable old vision plan/result; record new runner/semantic version separately')
    parser.add_argument('--env-file',type=Path,action='append',default=[],help='Optional existing private dotenv file, loaded only with --execute; later files override earlier files')
    args=parser.parse_args(argv)
    if args.out.resolve().is_relative_to(ROOT.resolve()):parser.error('--out must be outside the repository')
    if args.layer=='semantic' and not (args.reuse_vision or args.reuse_receipt_vision):
        parser.error('semantic requires --reuse-vision or --reuse-receipt-vision')
    if args.semantic_transport=='sdk' and args.layer!='vision' and not args.runtime_url:
        parser.error('SDK execution requires an explicit --runtime-url, even for preparation')
    if args.resume_sdk and not (args.layer=='semantic' and args.semantic_transport=='sdk' and args.reuse_vision):
        parser.error('--resume-sdk requires semantic/sdk with an existing --reuse-vision result')
    plan=prepare(args.out,args.input_manifest)
    chosen=list(CASES) if args.case=='all' else [args.case]
    variants=['baseline','enlarged'] if args.variant=='both' else [args.variant]
    print(json.dumps(dict(mode='execute' if args.execute else 'prepared_only',cases=chosen,variants=variants,
        layer=args.layer,plan_sha256=sha(encoded(plan)),private_output=str(args.out),
        maximum_new_calls=len(chosen)*len(variants)*(2 if args.layer=='both' else 1)),ensure_ascii=True))
    if not args.execute:return 0
    if plan['visual_prompt_sha256'] != sha(SYSTEM_PROMPT.encode()) or (not args.resume_sdk and plan['semantic_prompt_sha256'] != sha(semantic_instructions().encode())):
        raise ValueError('PROMPTS_CHANGED_PREPARE_NEW_OUTPUT_FOLDER')
    changed={path:dict(old=digest,current=sha((ROOT/path).read_bytes())) for path,digest in plan['source_code'].items()
             if sha((ROOT/path).read_bytes())!=digest}
    allowed={'code/backend/scripts/parse_bad_case_pair.py','code/backend/app/assistant_business.py'} if args.resume_sdk else set()
    if any(path.replace('\\','/') not in allowed for path in changed):
        raise ValueError('CODE_CHANGED_PREPARE_NEW_OUTPUT_FOLDER')
    label='semantic-sdk-resume' if args.resume_sdk else args.layer
    result_file=args.out/f"result-{label}-{args.case}-{args.variant}.private.json"
    if result_file.exists():raise ValueError('RESULT_EXISTS_USE_NEW_OUTPUT_FOLDER_OR_DIFFERENT_LAYER')
    import httpx
    if args.env_file:
        from dotenv import load_dotenv
        for env_file in args.env_file:
            if not env_file.is_file():raise ValueError('PRIVATE_ENV_FILE_NOT_FOUND')
            load_dotenv(env_file,override=True)
    cfg=ParserSettings()  # existing process env/.env; never print config or key
    cfg.vision_model=APPROVED_VISION_MODEL; cfg.semantic_model=APPROVED_SEMANTIC_MODEL; cfg.vision_image_enabled=True
    reused=read(args.reuse_vision) if args.reuse_vision else None
    if reused and reused.get('plan_sha256')!=sha(encoded(plan)):
        raise ValueError('REUSED_RESULT_INPUT_OR_PROMPT_VERSION_MISMATCH')
    report=dict(plan_sha256=sha(encoded(plan)),transport='production visual provider; semantic='+args.semantic_transport,
        reused_vision_sha256=sha(args.reuse_vision.read_bytes()) if args.reuse_vision else None,results={})
    if args.resume_sdk:
        report['sdk_resume']=dict(changed_dependencies=changed,
            runner_sha256=sha(Path(__file__).read_bytes()),semantic_prompt_sha256=sha(semantic_instructions().encode()),
            runtime_url=args.runtime_url,model_selection='runtime default; no override',
            original_plan_preserved=True,vision_reexecuted=False)
    with httpx.Client(timeout=cfg.request_timeout,follow_redirects=False) as client:
        recorder=RecordedClient(client); provider=OpenAICompatibleVisionProvider(cfg,recorder)
        for name in chosen:
            case=plan['cases'][name];report['results'][name]={}
            for variant in variants:
                views=pages_from(case,variant,args.out);entry={};report['results'][name][variant]=entry
                if args.layer in ('vision','both'):entry['vision']=run_layer(provider,recorder,case,views,'vision')
                if args.layer in ('semantic','both'):
                    previous=entry.get('vision') or ((reused or {}).get('results',{}).get(name,{}).get(variant,{}).get('vision'))
                    if previous and previous.get('status')=='returned':candidates=previous['candidates']
                    elif args.reuse_receipt_vision:candidates=[c for c in case['field'].get('candidates',[]) if c.get('method')=='vision']
                    else:
                        entry['semantic']=dict(status='skipped',reason='vision layer failed or reusable result missing')
                        continue
                    entry['semantic']=(run_sdk_layer(case,candidates,args.runtime_url) if args.semantic_transport=='sdk'
                                       else run_layer(provider,recorder,case,views,'semantic',candidates))
                save(args.out/f'checkpoint-{label}-{name}-{variant}-{time.time_ns()}.private.json',entry)
    save(result_file,report)
    states=[r.get('status') for case in report['results'].values() for variant in case.values() for r in variant.values()]
    print(json.dumps(dict(result_file=str(result_file),states=states),ensure_ascii=True))
    return 0 if all(s=='returned' for s in states) else 2


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as exc:
        print(json.dumps(dict(status='setup_or_execution_failed',error_type=type(exc).__name__)),file=sys.stderr)
        raise SystemExit(2)
