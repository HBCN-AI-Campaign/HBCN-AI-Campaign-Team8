"""Run-bound assistant writes to working values; never to human verification."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import uuid

from fastapi import HTTPException

from . import models
from .assistant_collaboration import run_task_code
from .assistant_service import task_for_user


def execute_field_write(db, session, user, run_id, operation):
    from .business_review.review_configuration import read_config
    from .business_review.service import lock_task_inputs
    from .business_review.pending_changes import record_input_change
    from .routers.tasks import _updated_document_fields
    from .schemas import DocFieldUpdate

    task = task_for_user(db, user, run_task_code(db, run_id, session))
    if task is None or user.role != models.Role.OPERATOR or task.submitted_by != user.id:
        raise HTTPException(403, '仅当前任务的创建经办人可让助手填写')
    task = lock_task_inputs(db, task)
    db.refresh(task)
    if read_config(task).get('assistant_fill_enabled') is not True:
        raise HTTPException(403, '助手填写开关已关闭；仍可分析，请手工填写')
    if task.status == models.TaskStatus.COMPLETED or (task.association_data or {}).get('_deleted'):
        raise HTTPException(409, '已归档或移除的任务不能填写')
    reason = str(operation.get('reason') or '').strip()
    if not reason or len(reason) > 2000:
        raise HTTPException(422, '请说明本次填写依据')
    data = deepcopy(task.association_data or {})
    batches = list(data.get('_assistant_field_batches') or [])
    is_undo = operation.get('action') == 'undo_case_fields'
    if is_undo:
        previous = next((item for item in batches if item['id'] == operation.get('batch_id')), None)
        if not previous or previous.get('undone'):
            raise HTTPException(409, '该填写批次不存在或已撤回')
        changes = [dict(doc_code=row['doc_code'], field_key=row['field_key'], value=row['old_value'],
                        expected_value=row['value']) for row in previous['changes']]
        original_sources = {(row['doc_code'], row['field_key']): row for row in previous['changes']}
    else:
        changes = operation.get('changes')
    if not isinstance(changes, list) or not 0 < len(changes) <= 500:
        raise HTTPException(422, '每批填写需包含1至500个字段')
    # Retry of the same model tool call returns the saved receipt, not another write.
    request_id = str(operation.get('request_id') or '')
    request_hash = hashlib.sha256(json.dumps({'changes': changes, 'reason': reason}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    for batch in batches:
        if request_id and batch.get('run_id') == run_id and batch.get('request_id') == request_id:
            if batch['request_hash'] != request_hash:
                raise HTTPException(409, '同一填写请求不能更换内容')
            return {'batch_id': batch['id'], 'written_count': len(batch['changes']), 'changes': batch['changes'], 'replayed': True}
    documents = {doc.doc_code: doc for doc in task.documents}
    staged = {}
    seen = set()
    receipt = []
    at = datetime.now(timezone.utc).isoformat()
    batch_id = uuid.uuid4().hex
    for change in changes:
        if not isinstance(change, dict):
            raise HTTPException(422, '字段修改格式无效')
        code, key = change.get('doc_code'), change.get('field_key')
        doc = documents.get(code)
        if doc is None or not isinstance(key, str) or key.startswith('_') or key not in (doc.fields or {}):
            raise HTTPException(422, '只能填写当前案现有业务字段，不可改原件或技术信息')
        if (code, key) in seen:
            raise HTTPException(422, '同一批次不能重复填写字段')
        seen.add((code, key))
        if 'expected_value' in change and change['expected_value'] != doc.fields.get(key):
            raise HTTPException(409, '字段已被随后修改，请读取当前值后再操作')
        update = DocFieldUpdate(field_key=key, value=change.get('value'))
        staged.setdefault(code, []).append(update)
    # The helper adjusts source links; any failed validation rolls back this transaction.
    for code, updates in staged.items():
        doc = documents[code]
        old = deepcopy(doc.fields or {})
        old_sources = deepcopy(doc.field_sources or {})
        source_sha = (old.get('_parsing') or {}).get('source_sha256')
        fields = _updated_document_fields(doc, updates)
        for update in updates:
            row = {'doc_code': code, 'field_key': update.field_key, 'old_value': old.get(update.field_key),
                   'value': fields.get(update.field_key),
                   'old_source': old_sources.get(update.field_key), 'source_sha256': source_sha}
            if is_undo:
                original = original_sources[(code, update.field_key)]
                saved_source = original.get('old_source')
                # Only replay the exact source captured by this batch for this original.
                # Legacy batches have no snapshot; absence never becomes invented evidence.
                if (source_sha and source_sha == original.get('source_sha256')
                        and isinstance(saved_source, dict) and saved_source):
                    doc.field_sources = {**(doc.field_sources or {}), update.field_key: deepcopy(saved_source)}
                    row['source_restored'] = True
                else:
                    row['source_restored'] = False
            receipt.append(row)
        edits = list(fields.get('_field_edits') or [])
        edits.extend({**row, 'actor_id': user.id, 'origin': 'assistant', 'at': at, 'batch_id': batch_id,
                      'reason': reason} for row in receipt if row['doc_code'] == code)
        doc.fields = {**fields, '_field_edits': edits}
    if is_undo:
        previous['undone'] = batch_id
    batch = {'id': batch_id, 'run_id': run_id, 'request_id': request_id, 'request_hash': request_hash,
             'actor_id': user.id, 'at': at, 'reason': reason, 'changes': receipt, 'undo_of': operation.get('batch_id') if is_undo else None}
    batches.append(batch)
    data['_assistant_field_batches'] = batches
    task.association_data = data
    record_input_change(db, task, user.id, {'kind': 'fields', 'doc_codes': sorted(staged),
                                           'field_keys': sorted({row['field_key'] for row in receipt})})
    db.commit()
    return {'batch_id': batch_id, 'written_count': len(receipt), 'changes': receipt,
            'requires_recheck': True, 'human_verification_changed': False}
