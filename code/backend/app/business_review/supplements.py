"""Apply real, receipt-bound supplements atomically; keep old material in audit."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import hashlib
from fastapi import HTTPException

from ..models import Document, Role, TaskStatus
from ..parsing.jobs import verified_document
from .service import input_fingerprint
from .adapter import document_sha256
from . import verifications


def supplement_input_digest(task, *, input_digest=None):
    """Include the last submitted batch so a prior round cannot be replayed."""
    digest = input_fingerprint(task) if input_digest is None else input_digest
    seq = max((batch.seq for batch in task.supplements), default=0)
    return hashlib.sha256(f'{digest}:{seq}'.encode('utf-8')).hexdigest() if seq else digest


def apply_supplement_locked(db, task, payload, user, *, update_fields):
    """Caller holds lock_task_inputs and owns the transaction and review audit."""
    if user.role!=Role.OPERATOR or task.submitted_by!=user.id:
        raise HTTPException(403,"只能为自己提交的任务补件")
    # 四态设计：补件由初审人自主发起（看完智能审核结果自行判断是否需要补件）。
    # 仅「待复核(to_recheck)」与「已完成(completed)」不可补件；其余（底层 PENDING，
    # 无论是否已有核对结果=待处理/智能审核中）均可补件。
    if task.status in (TaskStatus.TO_RECHECK, TaskStatus.COMPLETED):
        raise HTTPException(409,"任务已提交终审或已归档，当前不可补件")
    current_digest=input_fingerprint(task)
    if payload.input_digest!=supplement_input_digest(task):
        raise HTTPException(409,"材料版本已变化，请刷新后重新提交补件")
    note=payload.note.strip()
    if payload.added_files:raise HTTPException(422,"请上传真实文件并完成解析，不能仅登记文件名")
    originals={d.doc_code:d for d in task.documents}
    prepared=[];replaced=set();seen_files=set();seen_hashes=set()
    # Validate the whole batch before changing any ORM document or task state.
    for incoming in payload.documents:
        if not incoming.parse_run_id:raise HTTPException(422,"补充文件必须提供服务器解析回执")
        target=originals.get(incoming.replaces_doc_code) if incoming.replaces_doc_code else None
        if incoming.replaces_doc_code and not target:raise HTTPException(422,"被替换单据不存在")
        if incoming.replaces_doc_code in replaced:raise HTTPException(422,"同一单据不能重复替换")
        if incoming.replaces_doc_code:replaced.add(incoming.replaces_doc_code)
        if incoming.pdf_file in seen_files:raise HTTPException(422,"同一原件不能重复添加")
        seen_files.add(incoming.pdf_file)
        try:fields,sources=verified_document(incoming,user.id,db=db)
        except (ValueError,FileNotFoundError,KeyError):
            raise HTTPException(422,"原件与解析回执校验失败，请核对文件及识别结果后重新提交") from None
        for item in incoming.field_verifications:
            try:verifications.validate(verifications.parse_status(item.status),item.source_ref)
            except ValueError as exc:raise HTTPException(422,str(exc)) from None
        if target and getattr(target.type_code,"value",target.type_code)!=incoming.type_code:
            raise HTTPException(422,"替换文件类别与原单据不同，请确认后作为新增材料提交")
        digest=document_sha256(incoming.pdf_file)
        other_hashes={document_sha256(d.pdf_file) for d in task.documents if d is not target}
        if not digest or digest in seen_hashes or digest in other_hashes:
            raise HTTPException(422,"原件重复或不可读取，请核对后提交，不能重复累计同一材料")
        seen_hashes.add(digest)
        fields["_parsing"]={**fields["_parsing"],"source_doc_code":incoming.doc_code}
        prepared.append((incoming,target,fields,sources))
    updates=[]
    for item in payload.field_updates:
        doc=originals.get(item.doc_code)
        if not doc or item.field_key.startswith("_") or item.field_key not in doc.fields:
            raise HTTPException(422,"补充字段不存在或为受保护的解析信息")
        if item.doc_code in replaced:raise HTTPException(422,"替换原件时请在识别结果中更正字段，不要同时修改旧单据")
        try:
            encoded=json.dumps(item.value,allow_nan=False)
            original=doc.fields[item.field_key]
            if len(encoded)>10000:raise ValueError()
            if isinstance(original,(list,dict,bool)) and type(item.value) is not type(original):raise ValueError()
        except (ValueError,TypeError):raise HTTPException(422,"字段值格式或类型无效，请保留原有明细结构") from None
        updates.append((doc,item))
    before=deepcopy([dict(doc_code=doc.doc_code,
        type_code=getattr(doc.type_code,"value",doc.type_code),pdf_file=doc.pdf_file,
        fields=doc.fields,field_sources=doc.field_sources,supplement_id=doc.supplement_id) for doc in task.documents])
    # 四态设计：补件时任务底层恒为 PENDING（待处理/智能审核中都是 PENDING 派生）。
    # 旧的 NEED_SUPPLEMENT→PENDING 一次性闸门已不存在；防重放改由上面的
    # input_digest 校验（含最新补件 seq）保证——过期批次会在那里被 409 拦下。
    # 这里把 needs_recheck 置 True，标记需重新核对。
    changed=db.query(type(task)).filter_by(id=task.id,status=TaskStatus.PENDING).update(
        {"status":TaskStatus.PENDING,"needs_recheck":True},synchronize_session=False)
    if changed!=1:
        db.rollback();raise HTTPException(409,"任务已更新，请刷新后再提交")
    changes=[];codes=set(originals);verification_inputs=[]
    for incoming,target,fields,sources in prepared:
        previous_document=deepcopy(dict(doc_code=target.doc_code,
            type_code=getattr(target.type_code,'value',target.type_code),pdf_file=target.pdf_file,
            fields=target.fields,field_sources=target.field_sources,supplement_id=target.supplement_id)) if target else None
        if not target:
            index=1
            while f"{incoming.type_code}-S{index:02d}" in codes:index+=1
            code=f"{incoming.type_code}-S{index:02d}";codes.add(code)
            target=Document(doc_code=code,type_code=incoming.type_code,fields={})
            task.documents.append(target)
        changes.append({"doc_code":target.doc_code,"source_doc_code":incoming.doc_code,
                        "replaces":incoming.replaces_doc_code,"previous_pdf":target.pdf_file,"pdf_file":incoming.pdf_file,
                        "previous_document":previous_document})
        if previous_document:
            # Bind every old assertion to the old original, including legacy rows.
            bindings=deepcopy((target.fields or {}).get("_field_verification_bindings") or {})
            for row in target.field_verifications:
                bindings.setdefault(str(row.id),verifications._binding(target,row.field_key))
            fields["_field_verification_bindings"]=bindings
        target.pdf_file=incoming.pdf_file;target.fields=fields;target.field_sources=sources
        verification_inputs.append((target,incoming.field_verifications))
    for doc,item in updates:
        key=item.field_key
        previous=doc.fields[key]
        old_source=deepcopy((doc.field_sources or {}).get(key))
        doc.fields=update_fields(doc,[item])
        edits=list(doc.fields.get("_field_edits") or [])
        edits.append({"field_key":key,"old_value":previous,"value":doc.fields[key],
                      "old_source":old_source,"source":(doc.field_sources or {}).get(key),
                      "actor_id":user.id,"at":datetime.now(timezone.utc).isoformat()})
        doc.fields={**doc.fields,"_field_edits":edits}
        changes.append({"doc_code":doc.doc_code,"field":key,"before":previous,"after":doc.fields[key]})
    task.supplement_note=note
    task.status=TaskStatus.PENDING
    task.needs_recheck=True
    db.flush()
    for doc,items in verification_inputs:
        for item in items:
            verifications.record(db,task=task,doc_id=doc.id,field_key=item.field_key,
                status=verifications.parse_status(item.status),basis_note=item.basis_note,
                source_ref=item.source_ref,actor=user)
    return {"previous_digest":current_digest,"submitted_digest":payload.input_digest,"previous_documents":before,
            "changes":changes,"reason_provided":bool(note)}
