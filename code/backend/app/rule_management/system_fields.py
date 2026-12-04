"""System inputs have no document field or OCR evidence counterpart."""
from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo

SYSTEM_FIELDS = frozenset({'review_business_date'})


def freeze_system_context(context=None):
    """Call at new review acceptance only; an existing context never reads clock."""
    if context is not None:
        return deepcopy(context)
    return {'review_business_date': datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()}


def system_value(snapshot, key):
    if key not in SYSTEM_FIELDS:
        return None
    return (snapshot.get('system_context') or {}).get(key)
