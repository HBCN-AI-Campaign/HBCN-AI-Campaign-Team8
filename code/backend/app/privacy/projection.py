"""Deterministic case-scoped identity projection; originals stay on the private side.

This is a field/recognisable-span masker, not a claim of universal PII detection.
The same literal has the same alias across files; role words stay in the text.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
import threading
from pathlib import Path

VERSION = 'case-privacy/1'
_LOCK = threading.RLock()
_SENSITIVE = re.compile(r'name|borrower|guarantor|payee|beneficiary|buyer|seller|remitter|company|signator|director|witness|contact|address|passport|identity|id_number|account|姓名|名称|名稱|人名|地址|身份证|身份證|证件|證件|账号|帳號|账户|賬戶|注册编号|註冊編號|借款人|担保人|擔保人|保证人|保證人|买方|買方|卖方|賣方|联系人|聯絡人', re.I)
_VALUES = {'value', 'raw_value', 'normalized_value', 'working_value', 'final_value', 'name', 'names'}
_PATTERNS = [
    ('ID', re.compile(r'(?<![\w])\d{17}[\dXx](?![\w])')),
    ('EMAIL', re.compile(r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}', re.I)),
    ('PHONE', re.compile(r'(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)')),
    ('ID', re.compile(r'(?<![A-Za-z0-9])[A-Z]{1,2}\d{6}\([0-9A]\)(?![A-Za-z0-9])')),
    ('ORG', re.compile(r'\b[A-Z][A-Za-z0-9&.,()\- ]{2,90}\b(?:Limited|LIMITED|Ltd\.?|LTD\.?|Corporation|CORPORATION|Co\.,?\s*Ltd\.?)\b')),
    ('ORG', re.compile(r'[\u4e00-\u9fffA-Za-z（）()]{2,45}(?:有限责任公司|有限責任公司|股份有限公司|有限公司)')),
    ('ORG', re.compile(r'\b[A-Z][A-Za-z0-9&.,()\- ]{2,90}\b(?:PLC|P\.L\.C\.|LLC|L\.L\.C\.|INC\.|Inc\.)', re.I)),
]
_LABELED = [
    ('PERSON', re.compile(r'(?:姓名|保证人|保證人|担保人|擔保人|签署人|簽署人|见证人|見證人|董事)\s*[:：]\s*([\u4e00-\u9fff·]{2,12})(?=[\s，,；;。\n]|$)')),
    ('PERSON', re.compile(r'(?:Name|Guarantor|Signatory|Witness|Director)\s*[:：]\s*([A-Z][A-Za-z\'\-]*(?:[ \t]+[A-Z][A-Za-z\'\-]*){1,4})(?=[,;\n]|$)', re.I)),
    ('IDENTIFIER', re.compile(r'(?:身份证(?:号码)?|身份證(?:號碼)?|证件(?:号码)?|護照(?:號碼)?|Passport(?:\s+No\.?)?|ID(?:\s+No\.?)?|账号|帳號|Account(?:\s+No\.?)?)\s*[:：]\s*([A-Za-z0-9][A-Za-z0-9\- ]{4,30})(?=[,;，；\n]|$)', re.I)),
]


def enabled(value):
    if not isinstance(value, dict):
        return False
    return value.get('privacy_enabled') is True or (value.get('task') or {}).get('privacy_enabled') is True or (value.get('review_config') or {}).get('privacy_enabled') is True


class Projection:
    def __init__(self, scope, values=None):
        self.scope = str(scope)
        self.values = dict(values or {})  # literal -> alias, private-side only
        self.field_paths = set()

    def add(self, value, kind='ENTITY'):
        if not isinstance(value, str):
            return
        value = value.strip()
        if len(value) < 2 or len(value) > 300 or value.startswith(('[', '⟦')) or value in {'未知', '未提供', '无', 'N/A', 'null', 'true', 'false'}:
            return
        digest = hashlib.sha256((self.scope+'\0'+value).encode()).hexdigest()[:16]
        self.values.setdefault(value, f'⟦{kind}_{digest}⟧')

    def collect(self, value):
        if isinstance(value, dict):
            definition = value.get('review_definition') or {}
            definitions = {item.get('code'): item.get('fields', []) for item in definition.get('document_types', [])}
            for doc in value.get('documents') or []:
                if not isinstance(doc, dict):
                    continue
                source_fields = doc.get('fields') or {}
                fields = ({row.get('key'): row.get('value') for row in source_fields if isinstance(row, dict)}
                          if isinstance(source_fields, list) else source_fields)
                parsing = fields.get('_parsing') or {}
                machines = dict(doc.get('machine_fields') or {})
                for key, row in (parsing.get('fields') or {}).items():
                    if isinstance(row, dict):
                        machines.setdefault(key, row.get('machine') or row)
                for key, machine in machines.items():
                    if isinstance(machine, dict) and _SENSITIVE.search(str(machine.get('label') or '')):
                        raw = fields.get(key)
                        self.add(raw)
                        if isinstance(raw, list):
                            for item in raw:
                                self.add(item)
                        self.field_paths.add(f"documents.{doc.get('doc_code')}.{key}")
                local_definition = doc.get('review_definition') or parsing.get('review_definition') or {}
                local_specs = next((row.get('fields', []) for row in local_definition.get('document_types', [])
                                    if row.get('code') == doc.get('type_code')), [])
                # Subject grouping carries its compact identity schema directly,
                # rather than repeating the entire frozen review definition.
                specs = [*(doc.get('field_definitions') or []),
                         *(local_specs or definitions.get(doc.get('type_code'), []))]
                for spec in specs:
                    source = spec.get('source_definition') or {}
                    if source.get('valueKind') in {'party_name', 'identifier', 'address'} or _SENSITIVE.search(spec.get('label', '')):
                        raw = fields.get(spec.get('key'))
                        if isinstance(raw, str):
                            self.add(raw)
                            self.field_paths.add(f"documents.{doc.get('doc_code')}.{spec['key']}")
                        elif isinstance(raw, list):
                            for item in raw:
                                self.add(item)
        def scalar_values(item):
            if isinstance(item, str):
                yield item
            elif isinstance(item, list):
                for child in item:
                    yield from scalar_values(child)
            elif isinstance(item, dict):
                for key, child in item.items():
                    if key in _VALUES:
                        yield from scalar_values(child)
        def walk(item, path=''):
            if isinstance(item, dict):
                label = str(item.get('label') or item.get('field_label') or '')
                if _SENSITIVE.search(label):
                    self.field_paths.add(path or label)
                    for raw in scalar_values(item):
                        self.add(raw)
                for key, child in item.items():
                    if _SENSITIVE.search(key) and key not in {'filename', 'rule_name', 'field_name', 'type_name', 'actor_name', 'display_name'}:
                        self.field_paths.add(f'{path}.{key}'.lstrip('.'))
                        if isinstance(child, (str, list)):
                            for raw in scalar_values(child):
                                self.add(raw)
                        elif isinstance(child, dict):
                            for raw in scalar_values(child):
                                self.add(raw)
                    walk(child, f'{path}.{key}'.lstrip('.'))
            elif isinstance(item, list):
                for index, child in enumerate(item):
                    walk(child, f'{path}[{index}]')
            elif isinstance(item, str):
                for kind, pattern in _PATTERNS:
                    for match in pattern.finditer(item):
                        self.add(match.group(), kind)
                for kind, pattern in _LABELED:
                    for match in pattern.finditer(item):
                        self.add(match.group(1), kind)
        walk(value)
        return self

    def transform(self, value, restore=False):
        replacements = [(alias, raw) if restore else (raw, alias) for raw, alias in self.values.items()]
        replacements.sort(key=lambda pair: len(pair[0]), reverse=True)
        if not replacements:
            return deepcopy(value)
        lookup = dict(replacements)
        pattern = re.compile('|'.join(re.escape(old) for old, _ in replacements))
        def apply(item):
            if isinstance(item, str):
                return pattern.sub(lambda match: lookup[match.group()], item)
            if isinstance(item, list):
                return [apply(child) for child in item]
            if isinstance(item, dict):
                # Keys are routing/field identities and never renamed.
                return {key: apply(child) for key, child in item.items()}
            return item
        return apply(value)

    def project(self, value):
        self.collect(value)
        projected = self.transform(value)
        def strings(item):
            if isinstance(item, str):
                yield item
            elif isinstance(item, list):
                for child in item:
                    yield from strings(child)
            elif isinstance(item, dict):
                for child in item.values():
                    yield from strings(child)
        if any(raw in text for text in strings(projected) for raw in self.values):
            raise ValueError('Known sensitive value remains in privacy projection')
        return projected

    @property
    def receipt(self):
        return {'version': VERSION, 'enabled': True, 'entity_count': len(self.values),
                'mapping_sha256': hashlib.sha256(json.dumps(self.values, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                'coverage': 'structured_identity_fields_and_recognisable_spans',
                'coverage_status': 'partial', 'known_value_residual_check': 'passed',
                'processed_fields': sorted(self.field_paths),
                'limitation': '未配置本地NER，未标记自由文本实体不保证全部识别'}


def task_projection(task):
    data = {'task': {'borrower': getattr(task, 'borrower', '')}, 'documents': []}
    definition = ((getattr(task, 'association_data', None) or {}).get('_review_config') or {}).get('definition') or {}
    definitions = {item.get('code'): item.get('fields', []) for item in definition.get('document_types', [])}
    projection = Projection(getattr(task, 'task_code', getattr(task, 'id', 'case')))
    for doc in getattr(task, 'documents', []):
        fields = deepcopy(doc.fields or {})
        code = getattr(doc.type_code, 'value', doc.type_code)
        for spec in definitions.get(code, []):
            original = spec.get('source_definition') or {}
            sensitive = original.get('valueKind') in {'party_name', 'identifier', 'address'} or _SENSITIVE.search(spec.get('label', ''))
            if sensitive and spec.get('key') in fields:
                projection.collect({'label': spec.get('label') or 'identity', 'value': fields[spec['key']]})
        # Machine field labels connect imported opaque IDs to identity semantics.
        data['documents'].append({'type_code': code, 'doc_code': getattr(doc, 'doc_code', ''), 'fields': fields})
    return projection.collect(data)


def _path(run_id):
    if not re.fullmatch(r'[a-f0-9-]{16,64}', str(run_id)):
        raise ValueError('Invalid privacy scope')
    from ..config import UPLOAD_DIR
    return UPLOAD_DIR / '.privacy' / (str(run_id)+'.json')


def load_projection(run_id, scope):
    with _LOCK:
        path = _path(run_id)
        if path.is_file():
            body = json.loads(path.read_text(encoding='utf-8'))
            if body['scope'] != str(scope):
                raise ValueError('Privacy scope mismatch')
            return Projection(scope, body['values'])
        return Projection(scope)


def save_projection(run_id, projection):
    with _LOCK:
        path = _path(run_id)
        prior = load_projection(run_id, projection.scope)
        prior.values.update(projection.values)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps({'scope': projection.scope, 'values': prior.values}, ensure_ascii=False), encoding='utf-8')
        temp.chmod(0o600)
        temp.replace(path)


def project_workspace_result(db, session, user, run_id, result):
    from ..assistant_collaboration import run_task_code
    from ..assistant_service import task_for_user
    from ..business_review.review_configuration import read_config
    task = task_for_user(db, user, run_task_code(db, run_id, session))
    if task is None or read_config(task).get('privacy_enabled') is not True:
        return result
    projection = load_projection(run_id, task.task_code)
    projection.values.update(task_projection(task).values)
    projected = projection.project(result)
    save_projection(run_id, projection)
    return {**projected, 'privacy': projection.receipt} if isinstance(projected, dict) else projected
