"""Idempotent task creation from an already persisted, authorized parse receipt."""
import re

from ..database import SessionLocal
from ..models import ExecutionRequest, ParsingTaskSubmission, Role, User
from ..schemas import TaskCreate
from .registry import register_handler
from .service import get_execution, store_result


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
        borrower = result.get('suggested_borrower') or ''
        borrower_source = result.get('suggested_borrower_source')
        if borrower_source == 'document_field:FACILITY_LETTER':
            # Also repair already-completed receipts without repeating OCR/AI.
            from ..parsing.borrower import borrower_suggestion
            borrower, borrower_source = borrower_suggestion(
                result.get('documents') or [], result.get('facility_context') or {})
        amount_value = result.get('suggested_amount')
        amount = str(amount_value).strip() if amount_value is not None else ''
        payload = TaskCreate(submission_run_id=parse_id, customer_no=result.get('suggested_customer_no'),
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
