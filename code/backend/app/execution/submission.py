"""Idempotent task creation from an already persisted, authorized parse receipt."""
import re
from pathlib import PurePosixPath

from fastapi import HTTPException

from ..database import SessionLocal
from ..models import ExecutionRequest, ParsingTaskSubmission, Role, User
from ..schemas import TaskCreate
from .registry import register_handler
from .service import get_execution, store_result


def require_document_types(documents, definition=None):
    """Expose an actionable input problem before atomic task import."""
    from ..parsing.registry import TYPE_LABELS
    allowed=set(TYPE_LABELS) | {row['code'] for row in (definition or {}).get('document_types', [])}
    unresolved=[doc for doc in documents if doc.get('type_code') not in allowed]
    if unresolved:
        names=[PurePosixPath(str(doc.get('source_filename') or doc.get('doc_code') or '未命名文件')
            .replace('\\','/')).name[:200] for doc in unresolved]
        raise HTTPException(status_code=400,detail=dict(code='DOCUMENT_TYPE_UNRESOLVED',filenames=names))


def submit_task(request: dict) -> dict:
    parse_id = request['payload']['parse_run_id']
    with SessionLocal() as db:
        parsed = get_execution(db, parse_id, request['owner_id'])
        existing = db.get(ParsingTaskSubmission, parse_id)
        if existing and existing.task.documents:
            saved = db.get(ExecutionRequest, request['id']).result or {}
            return {**saved, 'task_id': existing.task_id, 'task_code': existing.task.task_code}
        if parsed['state'] != 'completed' or not isinstance(parsed.get('result'), dict):
            raise ValueError('PARSE_RESULT_NOT_READY')
        result = parsed['result']
        require_document_types(result.get('documents') or [], (result.get('review_config') or {}).get('definition'))
        task = existing.task if existing else None
        review_config = result.get('review_config') or {}
        guarantee_case = review_config.get('rule_set_id') in {'guarantee_corporate', 'guarantee_personal'}
        case_identity = bool(task and (guarantee_case or (task.case_customer_no and task.customer_name_zh and task.customer_name_en)))
        borrower = (task.customer_name_en or '') if case_identity else (result.get('suggested_borrower') or '')
        borrower_source = 'operator_case_input' if case_identity and borrower else result.get('suggested_borrower_source')
        if not case_identity and borrower_source == 'document_field:FACILITY_LETTER':
            from ..parsing.borrower import borrower_suggestion
            borrower, borrower_source = borrower_suggestion(result.get('documents') or [], result.get('facility_context') or {})
        amount_value = result.get('suggested_amount')
        amount = str(amount_value).strip() if amount_value is not None else ''
        payload = TaskCreate(submission_run_id=parse_id,
            **{k:v for k,v in (result.get('review_config') or {}).items()
               if k in {'rule_set_id','assistant_fill_enabled','privacy_enabled'}},
            customer_no=task.case_customer_no if case_identity else result.get('suggested_customer_no'),
            customer_name_zh=task.customer_name_zh if case_identity else None,
            customer_name_en=task.customer_name_en if case_identity else None,
            association_confirmation_required=bool(task.association_confirmation_required) if case_identity else False,
            borrower=borrower, drawdown_currency=result.get('suggested_currency') or '',
            drawdown_amount=amount if re.fullmatch(r'\d+(?:\.\d+)?', amount) else None,
            documents=[dict(parse_run_id=parse_id, doc_code=doc['doc_code'], type_code=doc['type_code'],
                pdf_file=doc.get('pdf_file'), fields={field['key']: field.get('value') for field in doc.get('fields', [])})
                for doc in result.get('documents', [])])
        if not payload.documents:
            raise ValueError('EMPTY_PARSE_RESULT')
        user = db.get(User, request['owner_id'])
        if user is None or not user.is_active or user.role != Role.OPERATOR:
            raise ValueError('SUBMITTER_UNAVAILABLE')
        from ..business_review.task_creation import create_task
        task = create_task(db, payload, user)
        saved = {'task_id': task.id, 'task_code': task.task_code,
                 'borrower_prefill': {'value': borrower, 'source': borrower_source}}
        store_result(db, request['id'], saved)
        db.commit()
        return saved


def register_handlers():
    register_handler('submit', submit_task)
