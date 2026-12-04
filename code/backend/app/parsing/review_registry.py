"""Request-local field definitions without mutating shared parser dictionaries."""
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
import hashlib
import json
import re

_definition = ContextVar('review_field_definition', default=None)
from ..rule_management.system_fields import SYSTEM_FIELDS


class ScopedMapping(Mapping):
    def __init__(self, base, kind):
        self.base = base
        self.kind = kind

    def _current(self):
        definition = _definition.get()
        if not definition or not definition.get('document_types'):
            return self.base
        return {row['code']: [deepcopy(field) for field in row['fields'] if field['key'] not in SYSTEM_FIELDS] if self.kind == 'fields' else row['label']
                for row in definition['document_types']}

    def __getitem__(self, key):
        return self._current()[key]

    def __iter__(self):
        return iter(self._current())

    def __len__(self):
        return len(self._current())


@contextmanager
def use_definition(definition):
    token = _definition.set(definition or None)
    try:
        yield
    finally:
        _definition.reset(token)


def scoped_pipeline(method):
    @wraps(method)
    def scoped(self, *args, **kwargs):
        with use_definition(getattr(self, 'review_definition', None)):
            return method(self, *args, **kwargs)
    return scoped


def scoped_result(method):
    @wraps(method)
    def scoped(result, *args, **kwargs):
        documents = result.get('documents', []) if isinstance(result, dict) else []
        definition = next((d.get('review_definition') for d in documents if d.get('review_definition')), None)
        if definition is None:
            return method(result, *args, **kwargs)
        with use_definition(definition):
            return method(result, *args, **kwargs)
    return scoped


def scoped_fields(method):
    @wraps(method)
    def scoped(type_code, fields, *args, **kwargs):
        definition = (fields.get('_parsing') or {}).get('review_definition') if isinstance(fields, dict) else None
        if not definition:
            return method(type_code, fields, *args, **kwargs)
        with use_definition(definition):
            return method(type_code, fields, *args, **kwargs)
    return scoped


def definition_version(definition):
    if not definition or not definition.get('document_types'):
        return ''
    return ':' + hashlib.sha256(json.dumps(definition, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def guess_configured_type(filename):
    definition = _definition.get()
    if not definition or not definition.get('document_types'):
        return None
    name = filename.casefold()
    matches = []
    for row in definition['document_types']:
        words = list(row.get('keywords') or []) + [row['label']]
        for part in re.split(r'[／/及]', row['label']):
            if len(part) >= 3:
                words.append(part)
        if '／' in row['label'] or '/' in row['label']:
            words.extend(re.split(r'[／/]', row['label']))
        for word in words:
            if str(word).casefold() in name:
                matches.append((len(str(word)), row['code']))
    return max(matches)[1] if matches else None
