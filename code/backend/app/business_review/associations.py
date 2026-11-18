"""Case-local projection and maker edits for the existing transaction-group receipt."""
from copy import deepcopy
from datetime import datetime, timezone

from fastapi import HTTPException, status

from .. import models
from .transaction_groups import SUPPORT, _supported_document_ids, maker_material_basis
from .verifications import field_decisions


_IDENTIFIER_FIELDS = ('contract_no', 'order_no', 'invoice_no', 'proforma_invoice_no',
                      'bill_of_lading_no', 'customs_declaration_no')
_PARTY_FIELDS = ('seller', 'supplier', 'supplier_name', 'payee', 'payee_name',
                 'beneficiary', 'beneficiary_name', 'buyer', 'remitter_name')
_PRIMARY_IDENTIFIER = {'COMMERCIAL_CONTRACT': 'contract_no', 'COMMERCIAL_ORDER': 'order_no',
                       'PROFORMA_INVOICE': 'invoice_no', 'WAYBILL': 'bill_of_lading_no',
                       'CUSTOMS_DECLARATION': 'customs_declaration_no'}


def _search_value(value):
    if isinstance(value, (list, tuple)):
        return ' / '.join(filter(None, (_search_value(item) for item in value)))
    if value is None or isinstance(value, (dict, bool)):
        return ''
    return ' '.join(str(value).split())


def _material_search(doc, type_code, fields):
    """Describe actual working fields; this does not infer or change a relation."""
    identifiers = [_search_value(fields.get(key)) for key in _IDENTIFIER_FIELDS]
    parties = [_search_value(fields.get(key)) for key in _PARTY_FIELDS]
    currency = _search_value(fields.get('currency'))
    amounts = [_search_value(fields.get(key)) for key in ('amount', 'total_amount')]
    primary = _search_value(fields.get(_PRIMARY_IDENTIFIER.get(type_code)))
    identifier = primary or next(filter(None, identifiers), '')
    party = next(filter(None, parties), '')
    amount = next(filter(None, amounts), '')
    short_parts = [doc.doc_code, identifier, party[:64], ' '.join(filter(None, (currency, amount)))]
    label = ' · '.join(dict.fromkeys(part for part in short_parts if part))
    search_text = ' '.join(dict.fromkeys(part for part in
        [doc.doc_code, type_code, *identifiers, *parties, currency, *amounts] if part))
    return label, search_text


def task_association_receipt(task, latest_run=None):
    data = deepcopy(task.association_data or {})
    receipt = data.get('receipt')
    if not isinstance(receipt, dict) and latest_run is not None:
        receipt = deepcopy((latest_run.decision_model or {}).get('transaction_groups'))
        if isinstance(receipt, dict):
            data = {'status': 'saved', 'required': False, 'confirmed': False,
                    'input_basis': receipt.get('input_basis'), 'receipt': receipt, 'events': []}
    if not isinstance(receipt, dict):
        # Older runs may predate association receipts. Expose actual payment
        # documents for manual selection without inventing any material edges.
        from .transaction_groups import resolve_groups
        receipt = resolve_groups(task, run_models=False)
        data = {**data, 'status': data.get('status', 'not_run'),
                'input_basis': receipt.get('input_basis'), 'receipt': receipt}
    if isinstance(receipt, dict):
        from .transaction_groups import restore_legacy_relation_ids
        receipt = restore_legacy_relation_ids(receipt, [
            {'doc_id': doc.id, 'doc_code': doc.doc_code,
             'type_code': getattr(doc.type_code, 'value', doc.type_code)} for doc in task.documents])
        # A saved receipt can predate a newly added PI. Expose its empty group
        # for the same manual editor without inventing edges or replacing old ones.
        groups = receipt.get('groups') or []
        represented = {group.get('payment_doc_id') for group in groups}
        for doc in task.documents:
            if (getattr(doc.type_code, 'value', doc.type_code) == 'PAYMENT_INSTRUCTION'
                    and doc.id not in represented):
                groups.append({'scope_id': 'payment:' + doc.doc_code, 'payment_doc_id': doc.id,
                    'relations': [], 'unmatched_references': [], 'value_origin': 'unknown',
                    'verification_status': 'missing', 'reason': '新增支付指令，尚未设置材料关联。',
                    'reminder': [], 'evidence_refs': [], 'source_verification': 'not_independently_verified'})
        receipt['groups'] = groups
    return data, receipt if isinstance(receipt, dict) else None


def association_out(task, latest_run=None, latest_execution=None):
    data, receipt = task_association_receipt(task, latest_run)
    documents = {doc.id: doc for doc in task.documents}
    materials = []
    for doc in task.documents:
        type_code = getattr(doc.type_code, 'value', doc.type_code)
        if type_code not in SUPPORT:
            continue
        fields = {key: value for key, value in (doc.fields or {}).items()
                  if not key.startswith('_')}
        fields.update({key: row['working_value'] for key, row in field_decisions(doc).items()})
        label, search_text = _material_search(doc, type_code, fields)
        materials.append({'doc_id': doc.id, 'doc_code': doc.doc_code, 'type_code': type_code,
                          'label': label, 'search_text': search_text, 'fields': fields})
    groups = []
    for group in receipt.get('groups', []) if receipt else []:
        payment_id = group.get('payment_doc_id')
        payment = documents.get(payment_id)
        if payment is None:
            continue
        related = _supported_document_ids(group) - {payment_id}
        material_ids = sorted(identity for identity in related if identity in documents and
            getattr(documents[identity].type_code, 'value', documents[identity].type_code) in SUPPORT)
        groups.append({'scope_id': group.get('scope_id', f'payment:{payment.doc_code}'),
            'payment_doc_id': payment_id, 'payment_doc_code': payment.doc_code,
            'material_doc_ids': material_ids, 'relations': deepcopy(group.get('relations') or []),
            'reason': group.get('reason') or ''})
    state = data.get('status')
    if not task.association_confirmation_required and not data:
        state = 'not_required'
    execution_state = (latest_execution or {}).get('state') or (latest_execution or {}).get('status')
    if state == 'queued' and execution_state == 'failed':
        state = 'failed'
    if state == 'queued' and execution_state == 'running':
        state = 'reviewing'
    if state in {'confirmed', 'saved'} and execution_state == 'running':
        state = 'reviewing'
    return {'task_code': task.task_code,
            'required': bool(task.association_confirmation_required),
            'status': state or ('awaiting_confirmation' if task.association_confirmation_required else 'not_required'),
            'confirmed': bool(data.get('confirmed')),
            'groups': groups,
            'materials': materials,
            'unassigned_document_ids': deepcopy((receipt or {}).get('unassigned_document_ids') or []),
            'events': deepcopy(data.get('events') or [])}


def update_receipt(task, selections, actor_id, *, confirm, latest_run=None):
    data, receipt = task_association_receipt(task, latest_run)
    if not receipt:
        raise HTTPException(status.HTTP_409_CONFLICT, '当前任务没有可调整的材料关联回执')
    docs = {doc.id: doc for doc in task.documents}
    groups = {group.get('payment_doc_id'): group for group in receipt.get('groups') or []
              if group.get('payment_doc_id') in docs}
    submitted = {item.payment_doc_id: item.material_doc_ids for item in selections}
    if set(submitted) != set(groups):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, '请为每笔支付指令提交当前材料选择')
    previous_ids = {payment_id: sorted(_supported_document_ids(group) - {payment_id})
                    for payment_id, group in groups.items()}
    for payment_id, material_ids in submitted.items():
        if len(material_ids) != len(set(material_ids)):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, '同一材料不能在同一支付组重复选择')
        payment_type = getattr(docs[payment_id].type_code, 'value', docs[payment_id].type_code)
        if payment_type != 'PAYMENT_INSTRUCTION':
            raise HTTPException(status.HTTP_400_BAD_REQUEST, '关联组必须对应本任务内的支付指令')
        relations = [edge for edge in groups[payment_id].get('relations') or []
                     if edge.get('kind') not in {'payment_contract', 'payment_support',
                                                'material_contract', 'material_reference'}]
        for material_id in material_ids:
            doc = docs.get(material_id)
            if doc is None or getattr(doc.type_code, 'value', doc.type_code) not in SUPPORT:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, '所选支持材料不属于当前任务或类型不适用')
            kind = 'payment_contract' if getattr(doc.type_code, 'value', doc.type_code) == 'COMMERCIAL_CONTRACT' else 'payment_support'
            relations.append({'kind': kind, 'from_doc_id': payment_id, 'to_doc_id': material_id,
                'association_status': 'supported', 'reason': 'Maker已调整本次材料关联；业务事实仍需依据原件审核。',
                'evidence_refs': []})
        groups[payment_id]['relations'] = relations
        groups[payment_id]['association_status'] = 'supported'
        groups[payment_id]['reason'] = 'Maker已调整本次材料关联；关系仍以原件证据为准。'
        groups[payment_id]['association_source'] = 'maker'
        groups[payment_id]['maker_material_basis'] = maker_material_basis(task, groups[payment_id])
    receipt['groups'] = list(groups.values())
    receipt['unassigned_document_ids'] = sorted(
        doc.id for doc in task.documents
        if getattr(doc.type_code, 'value', doc.type_code) in SUPPORT
        and all(doc.id not in _supported_document_ids(group) for group in receipt['groups']))
    now = datetime.now(timezone.utc).isoformat()
    events = list(data.get('events') or [])
    changes = []
    for payment_id, material_ids in submitted.items():
        changes.append({'payment_doc_id': payment_id, 'material_doc_ids': material_ids,
                        'previous_material_doc_ids': previous_ids[payment_id]})
    requires_confirmation = bool(task.association_confirmation_required)
    status_text = ('confirmed' if requires_confirmation else 'saved') if confirm else 'awaiting_confirmation'
    events.append({'action': 'association_confirmed' if confirm and requires_confirmation else 'association_adjusted',
                   'actor_id': actor_id, 'at': now, 'changes': changes})
    return {'status': status_text,
            'required': requires_confirmation, 'confirmed': bool(confirm and requires_confirmation),
            'confirmed_by': actor_id if confirm and requires_confirmation else None,
            'confirmed_at': now if confirm and requires_confirmation else None,
            'input_basis': receipt.get('input_basis'), 'receipt': receipt, 'events': events}
