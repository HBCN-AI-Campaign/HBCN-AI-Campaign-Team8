"""Accept calibrated, deployment-approved classifier outputs, not self-reported scores."""
from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .contracts import Finding, Snapshot

# A model can interpret these facts; it cannot invent them. Each listed document
# class must exist and every instance must supply the listed verified fields.
SEMANTIC_CONTEXT = {
    "A02": {"DRAWDOWN_INSTRUCTION": ("lender_branch",), "FACILITY_LETTER": ("lender_branch",)},
    "A05": {"DRAWDOWN_INSTRUCTION": ("tranche",), "FACILITY_LETTER": ("tranche",)},
    "A06": {"DRAWDOWN_INSTRUCTION": ("facility",), "FACILITY_LETTER": ("facility",)},
    "A09": {"DRAWDOWN_INSTRUCTION": ("interest_period",), "FACILITY_LETTER": ("interest_periods",)},
    "A10": {"DRAWDOWN_INSTRUCTION": ("interest_rate",), "FACILITY_LETTER": ("interest_rate",)},
    "A11": {"DRAWDOWN_INSTRUCTION": ("drawdown_date", "maturity_date", "repayment_schedule"), "FACILITY_LETTER": ("term",)},
    "A12": {"DRAWDOWN_INSTRUCTION": ("purpose", "facility"), "FACILITY_LETTER": ("purpose", "facility")},
    "A15": {"DRAWDOWN_INSTRUCTION": ("standard_confirmation",)},
    "B02": {"PAYMENT_INSTRUCTION": ("amount", "amount_in_words", "currency")},
    "C01": {"FACILITY_LETTER": ("borrower",), "PAYMENT_INSTRUCTION": ("remitter_name",)},
    "T03": {"COMMERCIAL_CONTRACT": ("goods_or_service",), "PROFORMA_INVOICE": ("goods_or_service",),
            "DRAWDOWN_INSTRUCTION": ("purpose", "facility"), "FACILITY_LETTER": ("purpose",)},
    "T05": {"COMMERCIAL_CONTRACT": ("seller",), "PROFORMA_INVOICE": ("seller",), "PAYMENT_INSTRUCTION": ("payee",)},
    "T10": {"COMMERCIAL_CONTRACT": ("unit_price", "price_unit", "currency", "goods_or_service", "floating_price_clause", "tax_basis"),
            "PROFORMA_INVOICE": ("unit_price", "price_unit", "currency", "goods_or_service", "tax_basis")},
    "T12": {"COMMERCIAL_CONTRACT": ("payee_account", "payee_bank"), "PAYMENT_INSTRUCTION": ("payee_account", "payee_bank")},
}


def semantic_refs(snapshot: Snapshot, rule_id: str) -> set[str] | None:
    """Return minimum supporting refs, or None when a model must abstain."""
    from .facility_terms import has_terms, scoped_refs
    if rule_id in {'A09','A10','A11','A12','A14','T03'} and has_terms(snapshot):
        return scoped_refs(snapshot,rule_id)
    if rule_id=="T12":return beneficiary_refs(snapshot)
    if rule_id=="T13":return payment_method_refs(snapshot)
    if rule_id=="T05":
        from .trade_parties import seller_refs
        return seller_refs(snapshot)
    if rule_id=="T04":
        from .trade_dates import timing_refs
        return timing_refs(snapshot)
    if rule_id=="T10":
        from .trade_prices import row_mode, pricing_refs
        if row_mode(*[d for d in snapshot.documents if d.type_code in {'COMMERCIAL_CONTRACT','COMMERCIAL_ORDER','PROFORMA_INVOICE','CUSTOMS_DECLARATION'}]):
            return pricing_refs(snapshot)
    required=SEMANTIC_CONTEXT.get(rule_id)
    if not required:return None
    refs=set()
    if rule_id=="T10":
        from .trade_terms import scope_refs
        scopes=scope_refs(snapshot,[d for d in snapshot.documents if d.type_code=="COMMERCIAL_CONTRACT"])
        if not scopes:return None
        refs.update(scopes)
    for kind,keys in required.items():
        docs=[d for d in snapshot.documents if d.type_code==kind]
        if not docs:return None
        for doc in docs:
            for key in keys:
                value=doc.fields.get(key)
                evidence=doc.sources.get(key)
                if value is None or value=="" or value==[] or not evidence or evidence.value!=value or not evidence.usable(allow_gold=snapshot.allow_gold):
                    return None
                refs.add(evidence.ref)
    if rule_id=="B02":
        from .rules import money
        for doc in snapshot.documents:
            if doc.type_code!="PAYMENT_INSTRUCTION":continue
            try:money(doc.fields['amount'])
            except (ValueError,TypeError):return None
            if any(not isinstance(doc.fields[key],str) or not doc.fields[key].strip()
                   for key in ('currency','amount_in_words')):return None
    return refs


def payment_method_refs(snapshot: Snapshot) -> set[str] | None:
    """Interpret the contract/order clauses, never an invented payment-order field."""
    from .rules import identifier
    contracts=[d for d in snapshot.documents if d.type_code=="COMMERCIAL_CONTRACT"]
    orders=[d for d in snapshot.documents if d.type_code=="COMMERCIAL_ORDER"]
    if len(contracts)!=1:return None
    refs=set()
    def need(doc,key):
        value=doc.fields.get(key);evidence=doc.sources.get(key)
        if value is None or value=="" or value==[] or not evidence or evidence.value!=value or not evidence.usable(allow_gold=snapshot.allow_gold):return False
        refs.add(evidence.ref);return True
    ct=contracts[0]
    from .trade_terms import scope_refs
    scopes=scope_refs(snapshot,[ct,*orders])
    if not scopes:return None
    refs.update(scopes)
    if not need(ct,"contract_no") or not identifier(ct.fields["contract_no"]):return None
    for source in [ct,*orders]:
        if source is not ct:
            if not need(source,"contract_no") or identifier(source.fields["contract_no"])!=identifier(ct.fields["contract_no"]):return None
        if source.fields.get("payment_terms") in (None,""):
            if not need(source,"payment_terms_absence_checked") or source.fields["payment_terms_absence_checked"] is not True:return None
            verification=source.sources["payment_terms_absence_checked"].verification
            if verification!="reviewer" and not (snapshot.allow_gold and verification=="gold_manual"):return None
        elif not need(source,"payment_terms") or not isinstance(source.fields["payment_terms"],str) or not source.fields["payment_terms"].strip():return None
    return refs


def beneficiary_refs(snapshot: Snapshot) -> set[str] | None:
    """T12 evidence is conditional on the details actually written in each source.

    Include trade/party linkage and every order; a bank-name interpretation cannot
    cite only one convenient contract and omit the remaining applicable facts.
    """
    contracts=[d for d in snapshot.documents if d.type_code=="COMMERCIAL_CONTRACT"]
    invoices=[d for d in snapshot.documents if d.type_code=="PROFORMA_INVOICE"]
    pays=[d for d in snapshot.documents if d.type_code=="PAYMENT_INSTRUCTION"]
    orders=[d for d in snapshot.documents if d.type_code=="COMMERCIAL_ORDER"]
    if len(contracts)!=1 or len(invoices)!=1 or not pays:return None
    refs=set()
    def need(doc,key):
        value=doc.fields.get(key);evidence=doc.sources.get(key)
        if value is None or value=="" or value==[] or not evidence or evidence.value!=value or not evidence.usable(allow_gold=snapshot.allow_gold):return False
        refs.add(evidence.ref);return True
    sources=[contracts[0],*orders]
    from .trade_terms import scope_refs
    scopes=scope_refs(snapshot,sources)
    if not scopes:return None
    refs.update(scopes)
    for doc in [*sources,invoices[0]]:
        if not all(need(doc,key) for key in ("contract_no","seller")):return None
    if not all(need(pay,"payee") for pay in pays):return None
    for source in sources:
        for key in ("payee_account","payee_bank"):
            if source.fields.get(key) in (None,""):
                if not need(source,"optional_fields_checked") or source.fields["optional_fields_checked"] is not True:return None
            elif not need(source,key) or not all(need(pay,key) for pay in pays):return None
    return refs


def supported_answer(snapshot: Snapshot, finding: Finding, refs: list[str]) -> bool:
    required=semantic_refs(snapshot,finding.rule_id)
    return bool(required and required<=set(refs) and valid_evidence(snapshot,refs))


def supports_disposition(snapshot: Snapshot, finding: Finding, refs: list[str], decision: str) -> bool:
    """Human sign-off cannot manufacture missing facts or external verification."""
    if not valid_evidence(snapshot,refs):return False
    required=semantic_refs(snapshot,finding.rule_id)
    relevant=required or {e.ref for e in finding.evidence}
    if not relevant or not set(refs)<=relevant:return False
    if decision=="fail":return True
    if finding.route in {"facts","external"}:return False
    return bool(required and required<=set(refs))


class ModelCertificate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    model_version: str
    calibration_report: str
    evaluation_report: str
    approved_rule_ids: set[str]
    accepted_precision: float = Field(ge=0, le=1)
    independent_sample_families: int = Field(ge=1)
    business_approved: bool = False
    release_digest: str | None = Field(default=None,pattern=r"^[0-9a-f]{64}$")


class ModelJudgment(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    status: Literal["pass", "fail", "pending"]
    reason: str = Field(min_length=1, max_length=4000)
    evidence_refs: list[str] = Field(min_length=1)
    model_version: str
    probability: float | None = Field(default=None, ge=0, le=1)


class DecisionProvider(Protocol):
    certificate: ModelCertificate | None

    async def judge(self, snapshot: Snapshot, finding: Finding) -> ModelJudgment | None: ...


class UnavailableDecision:
    certificate = None

    def __init__(self, *, fingerprint=None, unavailable_reason="决策模型尚未部署或尚无合格独立验收报告，转交语言模型"):
        import hashlib
        self.fingerprint=fingerprint or hashlib.sha256(b"business-review-decision:unconfigured").hexdigest()
        self.unavailable_reason=unavailable_reason

    async def judge(self, snapshot, finding):
        return None


def valid_evidence(snapshot: Snapshot, refs: list[str]) -> bool:
    allowed = {e.ref for d in snapshot.documents for e in d.sources.values()
               if d.fields.get(e.field) == e.value and e.usable(allow_gold=snapshot.allow_gold)}
    return bool(refs) and len(refs) == len(set(refs)) and set(refs) <= allowed


def accept_decision(snapshot: Snapshot, finding: Finding, answer: ModelJudgment,
                    certificate: ModelCertificate | None) -> bool:
    return bool(
        finding.status == "pending" and finding.route == "semantic"
        and certificate and certificate.business_approved
        and certificate.calibration_report.strip() and certificate.evaluation_report.strip()
        and certificate.accepted_precision >= .90
        and finding.rule_id in certificate.approved_rule_ids
        and answer.model_version == certificate.model_version
        and answer.status in {"pass", "fail"}
        and answer.probability is not None and answer.probability >= .90
        and supported_answer(snapshot, finding, answer.evidence_refs)
    )
