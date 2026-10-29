"""Task-name prefill from the existing receipt, separate from borrower verification."""


def borrower_suggestion(documents, context):
    def find(type_code, key):
        matches = [doc for doc in documents if doc['type_code'] == type_code]
        if len(matches) != 1:
            return None
        return next((field.get('value') for field in matches[0].get('fields', [])
                     if field['key'] == key), None)

    name = find('DRAWDOWN_INSTRUCTION', 'borrower')
    if name:
        return name, 'document_field:DRAWDOWN_INSTRUCTION'
    borrowers = context.get('borrowers') or []
    selected = next((row for row in borrowers
                     if row['id'] == context.get('selected_borrower_id')), None)
    value = (selected or {}).get('value') or {}
    if value.get('name_local') or value.get('name'):
        return value.get('name_local') or value['name'], 'fol_borrower_registry'
    # An unresolved group register is not the party to this transaction. Keep
    # the complete list in the receipt for AI; do not split or truncate it.
    if len(borrowers) <= 1:
        name = find('FACILITY_LETTER', 'borrower')
        if name:
            return name, 'document_field:FACILITY_LETTER'
    remitter = find('PAYMENT_INSTRUCTION', 'remitter_name')
    return (remitter, 'payment_remitter_assumption') if remitter else ('', 'none')
