"""Build original hashes + offline gold reports. No source PDF is copied or uploaded."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.business_review.dataset import build_manifest, gold_snapshot
from app.business_review.graph import run_review


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--source-root",type=Path,required=True)
    parser.add_argument("--output-dir",type=Path,required=True)
    args=parser.parse_args()
    manifest=build_manifest(args.source_root)
    args.output_dir.mkdir(parents=True,exist_ok=True)
    (args.output_dir/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    reports={}
    for pack in ("8","9","10"):
        snapshot=gold_snapshot(pack,manifest=manifest)
        report=await run_review(snapshot)
        by_id={f.id:f for f in report.findings}
        expected={"B01":"fail","T05":"pending","T10":"pending","T01:IV1":"fail" if pack=="10" else "pass"}
        for key,status in expected.items():
            if by_id[key].status!=status:raise AssertionError(f"pack {pack} {key}: expected {status}, got {by_id[key].status}")
        (args.output_dir/f"pack-{pack}.json").write_text(json.dumps({"snapshot":snapshot.model_dump(mode="json"),"report":report.model_dump(mode="json")},ensure_ascii=False,indent=2),encoding="utf-8")
        reports[pack]={"counts":report.counts,"ready_to_complete":report.ready_to_complete,
                       "key_findings":[f.model_dump(mode="json",include={"rule_id","status","reason"}) for f in report.findings if f.rule_id in {"B01","T01","T05","T10"}]}
    summary={"file_count":len(manifest["files"]),"provenance":"manual_gold_not_ocr","key_expectations_verified":True,"packs":reports}
    (args.output_dir/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=="__main__":asyncio.run(main())
