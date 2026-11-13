"""Saved input changes are reviewed only by an explicit business command."""
from copy import deepcopy
from datetime import datetime, timezone


def record_input_change(db, task, actor_id, scope):
    data = deepcopy(task.association_data or {})
    pending = data.get('pending_review_changes') or {}
    codes = set(pending.get('doc_codes') or []) | set(scope.get('doc_codes') or [])
    codes.update(row['doc_code'] for row in scope.get('changes') or [] if row.get('doc_code'))
    data['pending_review_changes'] = {
        'doc_codes': sorted(codes),
        'field_keys': sorted(set(pending.get('field_keys') or []) | set(scope.get('field_keys') or [])),
        'document_types': sorted(set(pending.get('document_types') or []) | set(scope.get('document_types') or [])),
        'association_changed': pending.get('association_changed', False) or scope.get('kind') == 'associations',
        'actor_id': actor_id, 'saved_at': datetime.now(timezone.utc).isoformat(),
    }
    task.association_data = data
    task.needs_recheck = True
    return data['pending_review_changes']
