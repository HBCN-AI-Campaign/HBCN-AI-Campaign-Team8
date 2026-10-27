"""Offline gold and original-file manifest. Never infer expected verdicts from folder labels."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .contracts import Evidence, ReviewDocument, Snapshot

GOLD_PATH=Path(__file__).resolve().parents[2]/"tests"/"fixtures"/"business-review"/"gold_facts.json"
FILE_TYPES={"FOL":"FACILITY_LETTER","提款指令":"DRAWDOWN_INSTRUCTION","支付指令":"PAYMENT_INSTRUCTION",
            "商业合同":"COMMERCIAL_CONTRACT","形式发票":"PROFORMA_INVOICE","运单":"WAYBILL","报关单":"CUSTOMS_DECLARATION"}


def gold_snapshot(pack: str, *, manifest: dict | None=None) -> Snapshot:
    data=json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    p=data["packs"][str(pack)]
    x=data["common"]
    def doc(code,kind,fields,file,quotes=None):
        quotes=quotes or {}
        entry=next((m for m in (manifest or {}).get("files",[]) if m["pack"]==str(pack) and m["type_code"]==kind),None)
        sha=entry["sha256"] if entry else None
        file=entry["relative_path"] if entry else file
        return ReviewDocument(doc_code=code,type_code=kind,fields=fields,file_sha256=sha,sources={
            key:Evidence(ref=f"{code}.{key}",doc_code=code,field=key,value=value,file=file,page=1,
                         quote=quotes.get(key,str(value)),verification="gold_manual")
            for key,value in fields.items()})
    documents=[
        doc("CT1","COMMERCIAL_CONTRACT",{"contract_no":x["contract_no"],"buyer":p["buyer"],"seller":p["seller"],
             "currency":x["currency"],"amount":p["contract_amount"],"quantity":x["contract_quantity"],"quantity_unit":"MT",
             "unit_price":p["contract_price"],"price_unit":"MT","goods_or_service":x["goods"]},"商业合同 - 编造完.pdf"),
        doc("IV1","PROFORMA_INVOICE",{"contract_no":p["invoice_contract"],"invoice_no":"9000123456","buyer":p["buyer"],"seller":p["seller"],
             "currency":x["currency"],"amount":x["invoice_amount"],"quantity":x["invoice_quantity"],"quantity_unit":"MT",
             "unit_price":x["invoice_price"],"price_unit":"MT","goods_or_service":x["goods"]},"形式发票 - 编造完.pdf"),
        doc("CD1","CUSTOMS_DECLARATION",{"contract_no":p["customs_contract"]},"报关单 - 编造完.pdf"),
        doc("PI1","PAYMENT_INSTRUCTION",{"currency":x["currency"],"amount":x["payment_amount"],"payee":p["seller"],"remitter_name":p["buyer"]},"支付指令 - 编造完.pdf"),
        doc("D1","DRAWDOWN_INSTRUCTION",{"currency":x["currency"],"amount":x["drawdown_amount"],"drawdown_date":"2026-10-12"},"提款指令 - 编造完.pdf"),
        doc("F1","FACILITY_LETTER",{},"FOL-编造完.pdf"),
        doc("BL1","WAYBILL",{},"运单 - 编造完.pdf"),
    ]
    return Snapshot(task_code=f"gold-pack-{pack}",business_date=data["business_date"],documents=documents,allow_gold=True)


def build_manifest(root: Path) -> dict:
    data=json.loads(GOLD_PATH.read_text(encoding="utf-8"))
    entries=[]
    for pack,info in data["packs"].items():
        matches=[p for p in root.iterdir() if p.is_dir() and p.name.startswith(info["folder_prefix"])]
        if len(matches)!=1:raise ValueError(f"第{pack}套原件目录必须唯一，当前{len(matches)}个")
        paths=sorted(matches[0].glob("*.pdf"))
        if len(paths)!=7:raise ValueError(f"第{pack}套应含7份PDF，当前{len(paths)}份")
        seen=set()
        for p in paths:
            kind=next((v for k,v in FILE_TYPES.items() if k.lower() in p.name.lower()),None)
            if kind is None or kind in seen:raise ValueError(f"原件类型不明确或重复：{p.name}")
            seen.add(kind)
            entries.append({"pack":pack,"relative_path":p.relative_to(root).as_posix(),"type_code":kind,
                            "sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"size_bytes":p.stat().st_size})
    return {"schema_version":1,"sample_family":data["sample_family"],"files":entries,"raw_files_copied":False}
