"""Task tombstones hide current work without deleting historical resources."""
from .models import ReviewTask


def visible_clause():
    return ReviewTask.association_data['_deleted'].as_boolean().is_not(True)


def is_deleted(task):
    return bool((task.association_data or {}).get('_deleted'))
