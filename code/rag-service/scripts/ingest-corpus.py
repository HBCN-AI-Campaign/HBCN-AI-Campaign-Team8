import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import settings
from app.manifest import SAFE_MANIFEST

PROCESSING_STATES = {"queued", "processing"}
STOPPED_STATES = {"ready", "quality_review", "quarantined", "failed", "withdrawn"}


def save_report(target, report):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def wait_for_document(client, document_id, *, timeout=600, interval=1):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("document processing deadline")
        response = client.get(f"/api/v1/documents/{document_id}", timeout=min(120, remaining))
        response.raise_for_status()
        document = response.json()
        if document["state"] in STOPPED_STATES:
            return document
        if document["state"] not in PROCESSING_STATES:
            raise ValueError("unknown document state")
        time.sleep(min(interval, max(0, deadline - time.monotonic())))


def ingest_selected(client, selected, target, *, timeout=600):
    """Checkpoint accepted IDs; never replay uploads or quality decisions."""
    report = []
    for path, fields in selected:
        item = {"name": path.name, "scope": fields["scope"], "state": "not_submitted"}
        report.append(item)
        try:
            content = path.read_bytes()
            item["sha256"] = hashlib.sha256(content).hexdigest()
            item["state"] = "submission_unknown"
            save_report(target, report)
            response = client.post("/api/v1/ingestions", data=fields, files={"file": (path.name, content)})
            response.raise_for_status()
            accepted = response.json()
            document = accepted["document"]
            item.update(id=document["id"], state=document["state"], created=accepted["created"])
            save_report(target, report)
            if document["sha256"] != item["sha256"]:
                raise ValueError("source digest mismatch")
            document = wait_for_document(client, item["id"], timeout=timeout)
            if document["sha256"] != item["sha256"]:
                raise ValueError("source digest mismatch")
            item.update(state=document["state"], chunks=document["chunk_count"],
                quality=document.get("quality"))
        except (httpx.HTTPError, TimeoutError, KeyError, ValueError, TypeError, OSError) as exc:
            # Do not echo provider bodies, authenticated URLs, or parsed source text.
            item["error_type"] = type(exc).__name__
            save_report(target, report)
            print("导入中断：", item["name"], item["error_type"], "；已保存进度，不自动重传", flush=True)
            break
        save_report(target, report)
        print(item["state"], path.name, item["chunks"], flush=True)
    return report


def selected_files(source_root):
    selected = []
    for relative in SAFE_MANIFEST["business_rules"][:4]:
        path = source_root / relative
        if not path.is_file():
            raise SystemExit(f"业务文件不存在：{path.name}")
        selected.append((path, {"scope": "business_rules"}))
    catalog = json.loads((ROOT / "knowledge-base/catalog.json").read_text(encoding="utf-8"))
    for document_id in ["cn-overseas-loan-banks-2022", "cn-overseas-loan-banks-2026-72"]:
        item = next(item for item in catalog["documents"] if item["id"] == document_id)
        path = ROOT / "knowledge-base/docs/cn" / f"{document_id}.pdf"
        if not path.is_file():
            raise SystemExit(f"法规文件不存在：{path.name}；先运行资料下载脚本")
        selected.append((path, {"scope": "law", "source_url": item["url"], "jurisdiction": item["jurisdiction"]}))
    return selected


def main():
    parser = argparse.ArgumentParser(description="仅导入明确白名单的4份业务资料与2份境外贷款通知；默认只预览")
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--base-url", help="执行时必须显式指定目标 RAG HTTP 地址")
    parser.add_argument("--report", type=Path, default=ROOT / "data/corpus-import.json")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    if args.execute and not args.base_url:
        parser.error("执行必须显式指定 --base-url，先核对独立目标实例")
    if args.execute and args.report.exists():
        parser.error("报告已存在，请用 --report 指定新的运行记录；不要覆盖旧进度")
    if args.execute and not settings.SERVICE_TOKEN:
        parser.error("执行需要在服务端配置 SERVICE_TOKEN")
    selected = selected_files(args.source_root.resolve())
    for path, fields in selected:
        print(fields["scope"], path.name, flush=True)
    if not args.execute:
        print("仅预览，未发送文件；加 --execute 才会入库")
        return
    with httpx.Client(base_url=args.base_url, headers={"Authorization": f"Bearer {settings.SERVICE_TOKEN}"}, timeout=120) as client:
        report = ingest_selected(client, selected, args.report)
    if len(report) != len(selected) or any(item["state"] != "ready" or "error_type" in item for item in report):
        raise SystemExit("导入未全部就绪；查看报告中的待复核/隔离/失败/中断状态，不能据此发布")


if __name__ == "__main__":
    main()
