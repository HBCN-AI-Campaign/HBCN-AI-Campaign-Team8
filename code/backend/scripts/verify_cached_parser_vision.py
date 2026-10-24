"""Real image verification using frozen OCR only; never sends another OCR request.

Run from backend with --source PDF --ocr-cache DIR --ai-env DOTENV --output DIR.
The output includes sensitive document fields and must remain outside Git.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.parsing.config import APPROVED_SEMANTIC_MODEL, ParserSettings
from app.parsing.contracts import ParseError
from app.parsing.pipeline import ParsingPipeline
from app.parsing.providers import OpenAICompatibleVisionProvider, SYSTEM_PROMPT
from scripts.evaluate_ocr_only import OcrBlockCache, _read_env_file


class OfflineTextIn:
    mode = "textin"

    def analyze(self, *args):
        raise AssertionError("OCR network call forbidden")

    analyze_pages = analyze


class RecordedSemantic:
    def __init__(self, provider, root):
        self.provider, self.root = provider, root
        self.calls = []
        self.visual = False

    def extract(self, pages, type_code, specs, *, visual):
        if visual and not self.visual:
            return []
        request = [SYSTEM_PROMPT, self.provider.cfg.vision_model, type_code, specs, visual,
                   [[p.number, hashlib.sha256(p.image).hexdigest(), self.provider._page_payload(p)] for p in pages]]
        key = hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        path = self.root / (key + ".json")
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        event = dict(visual=visual, pages=[p.number for p in pages], started_at=datetime.now(timezone.utc).isoformat())
        self.calls.append(event)
        start = time.monotonic()
        try:
            result = self.provider.extract(pages, type_code, specs, visual=visual)
            event.update(status="completed", usage=self.provider.last_usage)
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return result
        except ParseError as exc:
            event.update(status="failed", code=str(exc), diagnostic=getattr(self.provider, "last_error", None))
            raise
        finally:
            event["seconds"] = round(time.monotonic() - start, 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--ocr-cache", required=True)
    parser.add_argument("--ai-env", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--replay-from", help="Revalidate preserved before/after candidates, with zero model calls")
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    raw = output / "semantic"
    raw.mkdir(exist_ok=True)
    source = Path(args.source)
    source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
    ai = _read_env_file(args.ai_env) if not args.replay_from else {}
    # Credentials enter only the process environment; never command arguments or reports.
    os.environ["PARSER_VISION_BASE_URL"] = ai.get("AI_BASE_URL", ai.get("PARSER_VISION_BASE_URL", ""))
    os.environ["PARSER_VISION_API_KEY"] = ai.get("AI_API_KEY", ai.get("PARSER_VISION_API_KEY", ""))
    # The service reads PARSER_VISION_MODEL from the same variables. This probe must
    # never pin a model of its own, or it validates something the service does not run.
    if not args.replay_from:
        os.environ["PARSER_VISION_MODEL"] = ai.get("PARSER_VISION_MODEL") or APPROVED_SEMANTIC_MODEL
    cfg = ParserSettings(_env_file=None, vision_image_enabled=True,
                         regional_retry_pages=0, visual_correction_fields=0, max_structure_calls=0, max_terms_calls=0)
    provider = OpenAICompatibleVisionProvider(cfg)
    semantic = RecordedSemantic(provider, raw)
    if args.replay_from:
        documents={phase:json.loads((Path(args.replay_from)/(phase+'.json')).read_text(encoding='utf-8'))
                   for phase in ('before','after')}
        if any(d.get('source_sha256')!=source_hash for d in documents.values()):
            raise ValueError('REPLAY_SOURCE_HASH_MISMATCH')

        def replay(pages, type_code, specs, *, visual):
            if visual and not semantic.visual:
                return []
            method='vision' if visual else 'ocr_semantic'
            ids={block.id for page in pages for block in page.blocks}
            # Re-use only the provider's original keys, not validation status/value.
            return [{k:c.get(k) for k in ('key','value','raw_value','block_ids','visual_state','reason')}
                    for field in documents['after' if visual else 'before']['fields']
                    for c in field['candidates'] if c['method']==method
                    and (not c['block_ids'] or set(c['block_ids']).issubset(ids))]

        semantic.extract=replay
    ocr = OcrBlockCache(OfflineTextIn(), Path(args.ocr_cache), offline=True)
    report = dict(created_at=datetime.now(timezone.utc).isoformat(), model=cfg.vision_model,
                  source_sha256=source_hash, ocr_live_calls=0,
                  replay_from=args.replay_from,
                  scope="cached OCR + model text/image evidence; not browser or business approval")
    try:
        for phase in ("before", "after"):
            semantic.visual = phase == "after"
            document = ParsingPipeline(cfg, ocr=ocr, semantic=semantic).parse_document(source, source.name)
            (output / (phase + ".json")).write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
            report[phase] = [dict(key=f["key"], status=f["status"], value=f["value"], source=f["source"], issues=f["issues"])
                             for f in document["fields"]]
            report[phase + "_issues"] = document["issues"]
            print(json.dumps(dict(phase=phase, accepted=sum(f["status"] == "accepted" for f in document["fields"]),
                                  issues=document["issues"]), ensure_ascii=False), flush=True)
    finally:
        report.update(calls=semantic.calls, ocr_pages_replayed=ocr.replay)
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        provider.close()


if __name__ == "__main__":
    main()
