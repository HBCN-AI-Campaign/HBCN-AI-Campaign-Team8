"""Case-local review choices; old cases retain their disbursement behaviour."""
from copy import deepcopy

DEFAULT_RULE_SET = 'disbursement'
GUARANTEE_RULE_SETS = frozenset({'guarantee_corporate', 'guarantee_personal'})


def _guarantee_definition(data):
    if data.get('rule_set_id') in GUARANTEE_RULE_SETS:
        return True
    definition = data.get('definition') or {}
    if set(definition.get('subject_roles') or []) & {'corporate_guarantee', 'personal_guarantee'}:
        return True
    return any(str(row.get('code') or '').startswith(('CGT_', 'PG_'))
               for row in definition.get('document_types') or [] if isinstance(row, dict))


def read_config(task):
    data = (getattr(task, 'association_data', None) or {}).get('_review_config') or {}
    return {
        **deepcopy(data),
        'rule_set_id': data.get('rule_set_id') or DEFAULT_RULE_SET,
        'assistant_fill_enabled': data.get('assistant_fill_enabled') is True,
        'privacy_enabled': data.get('privacy_enabled') is True,
    }


def is_guarantee(task):
    config = read_config(task)
    # Legacy configurations have no stage. Infer only for this workflow choice;
    # never add inferred fields to saved/fingerprinted configuration payloads.
    stage = config.get('business_stage')
    return stage in (None, '', 'pre_loan') and _guarantee_definition(config)


def freeze_config(db, rule_set_id=DEFAULT_RULE_SET, assistant_fill_enabled=False, privacy_enabled=False):
    if rule_set_id == DEFAULT_RULE_SET:
        return {'rule_set_id': DEFAULT_RULE_SET, 'assistant_fill_enabled': bool(assistant_fill_enabled),
                'business_stage': 'disbursement',
                'privacy_enabled': bool(privacy_enabled), 'definition': {}, 'definition_version': 1,
                'name': '放款文件审核'}
    from ..rule_management.rule_sets import get_rule_set
    rule_set = get_rule_set(db, rule_set_id)
    if not rule_set['enabled']:
        raise ValueError('该规则集已停用，请选择可用规则集')
    return {
        'rule_set_id': rule_set_id,
        'business_stage': rule_set['business_stage'],
        'assistant_fill_enabled': bool(assistant_fill_enabled),
        'privacy_enabled': bool(privacy_enabled),
        'definition': deepcopy(rule_set['definition']),
        'definition_version': rule_set['version'],
        'name': rule_set['name'],
    }


def store_config(task, config):
    task.association_data = {**(task.association_data or {}), '_review_config': deepcopy(config)}


def snapshot_for_task(db, task, *, system_context=None):
    from ..rule_management.service import capture_snapshot
    snapshot = capture_snapshot(db, read_config(task)['rule_set_id'])
    if is_guarantee(task):
        from .subject_groups import subject_view
        from ..rule_management.system_fields import freeze_system_context
        snapshot['subjects'] = subject_view(task)
        snapshot['system_context'] = freeze_system_context(system_context)
    return snapshot


def scoped_task_review(method):
    from functools import wraps
    @wraps(method)
    def wrapped(task, *args, **kwargs):
        from ..parsing.review_registry import use_definition
        with use_definition(read_config(task).get('definition')):
            return method(task, *args, **kwargs)
    return wrapped
