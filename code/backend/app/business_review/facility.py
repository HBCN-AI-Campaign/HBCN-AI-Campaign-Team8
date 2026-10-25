"""Adapt verified parser collections to the nominal-limit business check.

Reuse the parser's association analysis, but accept only server-receipt facts
with independently usable provenance. Operator selection is a proposal, not an
independent reviewer confirmation, and never supplies missing machine facts.
"""
from copy import deepcopy
import hashlib
import json

from .contracts import Evidence, FacilityAssessment

COLLECTIONS={"borrowers","facility_limits","borrower_allocations"}
ROW_COLLECTIONS=COLLECTIONS|{"facility_terms"}


def _cell_evidence(doc,field,index,column,cell,value):
    if not isinstance(cell,dict) or cell.get("value")!=value or cell.get("issues"):
        return []
    sources=cell.get("sources")
    if not isinstance(sources,list) or not sources:return []
    evidence=[]
    for part,source in enumerate(sources):
        try:
            evidence.append(Evidence(ref=f"{doc.doc_code}._records.{field}[{index}].{column}:{part}",
                doc_code=doc.doc_code,field=f"_records.{field}[{index}].{column}",value=value,
                file=next(iter(doc.sources.values())).file if doc.sources else None,
                page=source["page"],bbox=source["bbox"],quote=source["text"],
                confidence=source["score"],verification="ocr"))
        except (ValueError,TypeError,KeyError):return []
    return evidence if all(e.usable() for e in evidence) else []


def assess_facility(task,receipt_documents,snapshot):
    fols=[d for d in receipt_documents if d["type_code"]=="FACILITY_LETTER"]
    if not any(f["key"] in ROW_COLLECTIONS for d in fols for f in d.get("fields",[])):
        if any(d.type_code=="FACILITY_LETTER" and ROW_COLLECTIONS.intersection(d.fields or {}) for d in task.documents):
            return FacilityAssessment(issues=["当前FOL授信明细缺少匹配原件摘要和提交人的有效解析回执，不能使用旧额度。"])
        return None
    from ..parsing.facility import analyze_facility
    from ..parsing.records import normalize_record,PROVENANCE

    current={d.doc_code:d for d in snapshot.documents}
    trusted=[];row_proofs={}
    for original in receipt_documents:
        doc=current[original["doc_code"]]
        dto=deepcopy(original)
        for field in dto.get("fields",[]):
            key=field["key"];proof=doc.sources.get(key)
            matches=proof and proof.value==doc.fields.get(key) and proof.usable()
            if key not in ROW_COLLECTIONS:
                # Includes independently audited scalar corrections.
                field["value"]=doc.fields.get(key)
                field["status"]="accepted" if matches else "needs_review"
                continue
            matches=matches and field.get("status")=="accepted" and field.get("value")==doc.fields.get(key)
            valid_rows=[]
            for index,row in enumerate(field.get("row_results") or []):
                cells=[]
                try:
                    if not isinstance(row,dict):raise ValueError("Invalid row")
                    value=normalize_record(row.get("value"),key)
                    row_cells=row.get("cells")
                    if not isinstance(row_cells,dict):raise ValueError("Invalid cell map")
                    for column,cell_value in value.items():
                        if column in PROVENANCE:continue
                        parts=_cell_evidence(doc,key,index,column,row_cells.get(column),cell_value)
                        if not parts:raise ValueError("Per-cell evidence is not usable")
                        cells.extend(parts)
                    if not matches or row.get("status")!="accepted" or row.get("issues"):raise ValueError("Unverified collection")
                    valid_rows.append(value)
                    row_proofs[(doc.doc_code,key,index)]=cells
                except (ValueError,TypeError,KeyError):
                    if isinstance(row,dict):
                        row["status"]="needs_review"
                        if not isinstance(row.get("value"),dict):row["value"]=None
                        if not isinstance(row.get("cells"),dict):row["cells"]={}
            # A partial register cannot prove the selected row's complete scope.
            complete=bool(valid_rows) and len(valid_rows)==len(field.get("row_results") or []) and valid_rows==field.get("value")
            field["status"]="accepted" if matches and complete else "needs_review"
            if not complete:
                for row in field.get("row_results") or []:
                    if isinstance(row,dict):row["status"]="needs_review"
                field["row_results"]=[r for r in field.get("row_results") or [] if isinstance(r,dict)]
        trusted.append(dto)
    context=analyze_facility(trusted,selection=None,task_request={"borrower":task.borrower,
        "drawdown_currency":task.drawdown_currency,"drawdown_amount":task.drawdown_amount})
    proposals=[]
    for document in task.documents:
        from ..parsing.current import current_parsing
        metadata=current_parsing(document.fields)
        if metadata is None:continue
        if not isinstance(metadata,dict):
            proposals.append({"invalid_metadata":metadata});continue
        facility_context=metadata.get("facility_context")
        if facility_context is None:continue
        if not isinstance(facility_context,dict):
            proposals.append({"invalid_context":facility_context});continue
        selection=facility_context.get("selection")
        if selection is not None:
            proposals.append(selection if isinstance(selection,dict) else {"invalid_selection":selection})
    proposal_digest=hashlib.sha256(json.dumps(proposals,sort_keys=True,ensure_ascii=False).encode()).hexdigest() if proposals else None
    issues=[i["message"] for i in context["issues"]]
    proposal_conflict=any(p.get("borrower_id")!=context["selected_borrower_id"] or
        p.get("allocation_id")!=context["selected_allocation_id"] for p in proposals)
    if proposal_conflict:issues.append("经办人手选授信关联未获当前原件唯一对应支持；需独立复核，手选关系不代替事实。")
    selected=[r for rows in (context["borrowers"],context["allocations"]) for r in rows
        if r["id"] in {context["selected_borrower_id"],context["selected_allocation_id"]}]
    evidence=[]
    for row in selected:
        evidence.extend(row_proofs.get((row["doc_code"],row["field_key"],row["row_index"]),[]))
    # Cite the group cap too; a borrower allocation alone is not the whole limit.
    nominal=context.get("nominal_limit") or {}
    for dto in trusted:
        if dto["doc_code"]!=nominal.get("doc_code"):continue
        field=next((f for f in dto["fields"] if f["key"]=="facility_limits"),{})
        for index,row in enumerate(field.get("row_results") or []):
            if (row.get("value") or {}).get("facility_name")==nominal.get("facility_name"):
                evidence.extend(row_proofs.get((dto["doc_code"],"facility_limits",index),[]))
    borrower=next((r.get("value") or {} for r in selected if r["field_key"]=="borrowers"),{})
    from .facility_terms import assess_terms
    terms=assess_terms(snapshot,trusted,context,row_proofs,evidence,proposal_conflict)
    return FacilityAssessment(status="ready" if context["status"]=="ready" and not proposal_conflict else "needs_review",
        issues=issues,borrower=borrower.get("name"),facility=nominal.get("facility_name"),
        limit_amount=nominal.get("amount"),limit_currency=nominal.get("currency"),
        comparison=context.get("comparison"),association_method=context.get("association_method"),
        proposal_digest=proposal_digest,evidence=list({e.ref:e for e in evidence}.values()),terms=terms)
