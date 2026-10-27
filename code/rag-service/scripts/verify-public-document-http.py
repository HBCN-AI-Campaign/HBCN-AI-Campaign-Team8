"""Explicit, paid real-service acceptance for one operator-authorized public PDF.

Does not discover credentials, start services, create schemas or retry failures.
Use an isolated service/schema. The second upload verifies existing deduplication.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx


def digest(content):
    return hashlib.sha256(content).hexdigest()


def verify(args):
    pdf = args.pdf.read_bytes()
    token = args.token_file.read_text(encoding="utf-8").strip()
    report = {"started_at": datetime.now(timezone.utc).isoformat(), "service": args.url,
              "file": args.pdf.name, "sha256": digest(pdf), "bytes": len(pdf),
              "source_url": args.source_url, "query": args.query}
    with httpx.Client(base_url=args.url, timeout=120, follow_redirects=False) as client:
        unauthorized = client.get("/api/v1/documents")
        assert unauthorized.status_code == 401, "missing-token access must be denied"
        client.headers["Authorization"] = "Bearer " + token
        response = client.post("/api/v1/ingestions", data={"scope": "law",
            "source_url": args.source_url, "jurisdiction": "CN"},
            files={"file": (args.pdf.name, pdf, "application/pdf")})
        response.raise_for_status()
        ingestion = response.json()
        doc_id = ingestion["document"]["id"]
        report.update(document_id=doc_id, created=ingestion["created"], upload_http=response.status_code)
        # Preserve the real ID even if polling/query later fails; inspect it before rerunning.
        args.output.write_text(json.dumps({**report, "result": "in_progress"},
                                         ensure_ascii=False, indent=2), encoding="utf-8")
        deadline = time.monotonic() + args.wait_seconds
        while True:
            response = client.get(ingestion["status_url"])
            response.raise_for_status()
            document = response.json()
            if document["state"] not in {"queued", "processing"}:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("document still processing; inspect existing ID, do not upload again")
            time.sleep(2)
        report.update(state=document["state"], stage=document["stage"],
                      chunk_count=document["chunk_count"], quality=document.get("quality"),
                      stages=[e["stage"] for e in document["events"]])
        assert document["sha256"] == report["sha256"]
        assert document["state"] == "ready", "inspect document failure/quality state before retrying"
        assert document["chunk_count"] > 0
        response = client.post("/api/v1/query", json={"query": args.query, "scope": "law", "top_k": 3})
        response.raise_for_status()
        evidence = response.json()["evidence"]
        matching = [item for item in evidence if item["document_id"] == doc_id]
        assert matching, "uploaded document was not retrieved"
        citations = []
        for item in matching:
            metadata = item["metadata"]
            chunk_id = metadata["chunk_id"]
            content = client.get(f"/api/v1/documents/{doc_id}/content", params={"chunk_id": chunk_id})
            content.raise_for_status()
            focus = content.json()["focus"]
            assert focus and focus["chunk_id"] == chunk_id
            assert item["page"] is not None and item["content"].strip()
            citations.append({"chunk_id": chunk_id, "page": item["page"], "score": item["score"],
                "content_sha256": digest(item["content"].encode()), "source_url": metadata.get("source_url"),
                "reader_url": metadata.get("reader_url"), "focus_verified": True})
        source = client.get(f"/api/v1/documents/{doc_id}/source")
        source.raise_for_status()
        assert digest(source.content) == report["sha256"], "downloaded source differs from uploaded PDF"
        assert source.headers["content-type"].startswith("application/pdf")
        duplicate = client.post("/api/v1/ingestions", data={"scope": "law", "source_url": args.source_url,
            "jurisdiction": "CN"}, files={"file": (args.pdf.name, pdf, "application/pdf")})
        duplicate.raise_for_status()
        duplicate = duplicate.json()
        assert not duplicate["created"] and duplicate["document"]["id"] == doc_id
        report.update(citations=citations, query_http=response.status_code, source_http=source.status_code,
                      original_sha256=digest(source.content), duplicate_reused=True, unauthorized_http=401,
                      finished_at=datetime.now(timezone.utc).isoformat(), result="pass")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--query", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wait-seconds", type=int, default=180)
    args = parser.parse_args()
    result = verify(args)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("result", "document_id", "sha256", "chunk_count")}))
