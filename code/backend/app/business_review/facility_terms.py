"""Consume receipt-owned FOL schedules; no global fallback or new clause parser."""
from .contracts import FacilityTermsAssessment
from ..parsing.normalization import compact


def has_terms(snapshot):
    context = snapshot.facility_assessment
    return bool(context and context.terms is not None) or any(
        d.type_code == 'FACILITY_LETTER' and 'facility_terms' in d.fields
        for d in snapshot.documents)


def assess_terms(snapshot, trusted, context, row_proofs, scope_evidence, proposal_conflict):
    if not any(f['key'] == 'facility_terms' for d in trusted
               if d['type_code'] == 'FACILITY_LETTER' for f in d.get('fields', [])):
        return None
    # A currency disagreement or missing FX blocks the amount check, but does
    # not erase an otherwise verified association or prove currency eligibility.
    scope_issues = [i['message'] for i in context['issues'] if i['code'] not in
                    {'CROSS_CURRENCY_COMPARISON', 'PERMITTED_CURRENCY_UNVERIFIED'}]
    if proposal_conflict:
        scope_issues.append('手选关联与当前原件唯一对应不符，不能使用该授信条款。')
    if not context.get('selected_borrower_id') or not context.get('selected_allocation_id'):
        scope_issues.append('借款人及授信分配尚未唯一关联。')
    application = context.get('term_application') or {}
    if application.get('status') != 'accepted':
        scope_issues.append('当前所选附表条款未完整核实，不能用单行候选代替完整范围。')
    assessment = FacilityTermsAssessment(
        status='ready' if not scope_issues else 'needs_review', issues=scope_issues,
        facility=application.get('facility_name'), schedule=application.get('schedule_name'),
        mapping_version=application.get('schema_version'), mapping_method=application.get('mapping_method'))
    current = {d.doc_code: d for d in snapshot.documents}

    def publish(evidence):
        refs = []
        for proof in evidence:
            doc = current[proof.doc_code]
            # A cross-page cell has one ref per source; retain every page instead
            # of replacing its first source with the last dictionary entry.
            key = proof.ref[len(proof.doc_code) + 1:]
            doc.fields[key] = proof.value
            doc.sources[key] = proof.model_copy(update={'field': key})
            refs.append(proof.ref)
        return refs

    assessment.scope_refs = publish(scope_evidence)
    for doc in trusted:
        if doc['doc_code'] != application.get('doc_code'):
            continue
        field = next((f for f in doc.get('fields', []) if f['key'] == 'facility_terms'), {})
        for index, row in enumerate(field.get('row_results') or []):
            value = row.get('value') or {}
            if compact(value.get('facility_name')) != compact(assessment.schedule):
                continue
            refs = publish(row_proofs.get((doc['doc_code'], 'facility_terms', index), []))
            if refs:
                assessment.clauses.setdefault(compact(value.get('clause_heading')), []).extend(refs)
    permitted = application.get('facts', {}).get('permitted_currencies') or {}
    if permitted.get('status') == 'accepted':
        from ..parsing.term_facts import CurrencyScope
        try:
            assessment.permitted_currencies = CurrencyScope.model_validate(permitted['value']).currencies
        except (ValueError, KeyError):
            assessment.issues.append('允许币种候选不符合已登记的严格事实契约。')
            assessment.status = 'needs_review'
    return assessment


def require_refs(check, refs):
    from .rules import FactsUnavailable
    available = {e.ref: (d, e) for d in check.snapshot.documents for e in d.sources.values()}
    if not refs:
        raise FactsUnavailable('缺少当前授信条款的逐格原件来源')
    for ref in sorted(set(refs)):
        if ref not in available:
            raise FactsUnavailable(f'{ref} 缺少当前原件来源')
        doc, evidence = available[ref]
        if check.get(doc, evidence.field) != evidence.value:
            raise FactsUnavailable(f'{ref} 已变化，须重新核实条款来源')


def require_scope(check):
    from .rules import FactsUnavailable
    context = check.snapshot.facility_assessment
    terms = context.terms if context else None
    if not terms or terms.status != 'ready':
        if context:
            check.evidence.extend(context.evidence)
        raise FactsUnavailable('本次提款的主体、授信及完整条款未对应；不能回退整份FOL的条件。' +
                               '；'.join(terms.issues if terms else []))
    dd, fol = check.one('DRAWDOWN_INSTRUCTION'), check.one('FACILITY_LETTER')
    for key in ('borrower', 'facility', 'currency', 'amount'):
        check.get(dd, key)
    if compact(dd.fields['facility']) != compact(terms.facility):
        raise FactsUnavailable('本次提款品种与已核实条款范围不一致')
    if dd.fields.get('tranche') in (None, '', 'NA', 'N/A'):
        check.checked_optional(dd)
    elif compact(check.get(dd, 'tranche')) != compact(check.get(fol, 'tranche')):
        raise FactsUnavailable('本次提款授信段与条款范围未对应')
    require_refs(check, terms.scope_refs)
    return terms


def scoped_refs(snapshot, rule_id):
    """Ordinary interest and the whole selected schedule, never default interest alone."""
    from .rules import Check, FactsUnavailable, iso_date
    requirements = {
        'A09': ('interest', {'DRAWDOWN_INSTRUCTION': ('interest_period',)}),
        'A10': ('interest', {'DRAWDOWN_INSTRUCTION': ('interest_rate',)}),
        'A11': ('utilization', {'DRAWDOWN_INSTRUCTION': ('drawdown_date', 'maturity_date', 'repayment_schedule')}),
        'A12': ('purpose', {'DRAWDOWN_INSTRUCTION': ('purpose',)}),
        'A14': ('disbursementofloanproceeds', {'DRAWDOWN_INSTRUCTION': ('disbursement_method',)}),
        'T03': ('purpose', {'DRAWDOWN_INSTRUCTION': ('purpose',),
                           'COMMERCIAL_CONTRACT': ('goods_or_service',), 'PROFORMA_INVOICE': ('goods_or_service',)}),
    }
    if rule_id not in requirements:
        return None
    heading, documents = requirements[rule_id]
    check = Check(snapshot)
    try:
        terms = require_scope(check)
        if not terms.clauses.get(heading):
            raise FactsUnavailable('所选授信没有已核实的对应条款，不能借用其他附表或罚息')
        # Related conditions can change a clause's meaning. Include the complete
        # selected schedule, even when just one heading triggered this rule.
        require_refs(check, [ref for refs in terms.clauses.values() for ref in refs])
        for kind, keys in documents.items():
            docs = check.all(kind)
            if not docs:
                raise FactsUnavailable('缺少本规则所需的支持材料')
            for doc in docs:
                for key in keys:
                    value = check.get(doc, key)
                    if rule_id == 'A11' and key in {'drawdown_date', 'maturity_date'}:
                        iso_date(value)
    except (FactsUnavailable, ValueError):
        return None
    return {e.ref for e in check.evidence}
