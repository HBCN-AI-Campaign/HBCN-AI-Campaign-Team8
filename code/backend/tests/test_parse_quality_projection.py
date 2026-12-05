from copy import deepcopy
from types import SimpleNamespace

from app.business_review.completion_gate import blocking_reason
from app.business_review.parse_quality_projection import build_source_checks, project_findings
from app.business_review.service import unresolved_findings


RULE_ID = 'OCR_PARSE_QUALITY_REVIEW'
FINDING_ID = 'OCR_QUALITY__CGT_GUARANTEE-01__cgt_field_5'
VALUE = 'current selected field value'
SOURCE_SHA = 'a' * 64
SOURCE = {'doc_code': 'CGT_GUARANTEE-01', 'source_sha256': SOURCE_SHA,
          'page': 2, 'bbox': [0.1, 0.1, 0.9, 0.2], 'method': 'ocr_semantic'}


def document(*, value=VALUE, source=SOURCE, receipt_sha=SOURCE_SHA, verification='verified'):
    machine = {'value': value, 'effective_value': value, 'verification_status': verification,
               'source': deepcopy(source)}
    return SimpleNamespace(id=73, doc_code='CGT_GUARANTEE-01', pdf_file='frozen.pdf',
        field_sources={'cgt_field_5': deepcopy(source) if source is not None else None},
        fields={'cgt_field_5': value, '_parsing': {'source_sha256': receipt_sha},
                '_parsing_current': {'fields': {'cgt_field_5': {'machine': machine, 'status': verification,
                                                               'final_value': value}}}},
        field_verifications=[])


def old_run():
    return SimpleNamespace(id=69, findings=[{
        'finding_id': FINDING_ID, 'rule_id': RULE_ID, 'tier': 'parse_quality',
        'status': 'needs_review', 'requires_resolution': True,
        'related_fields': [{'doc_id': 73, 'field_key': 'cgt_field_5'}],
    }])


def event_with_proof(doc=None):
    doc = doc or document()
    checks = build_source_checks(old_run(), [doc], cached_only=True, current_diagnostic_ids=[],
                                 document_ids=[73], field_keys=['cgt_field_5'])
    return SimpleNamespace(run_id=69, action='resolve_fields_ai',
        detail={'cached_only': True, 'current_source_checks': checks})


class EventQuery:
    def __init__(self, event):
        self.event = event

    def filter_by(self, **_kwargs):
        return self

    def order_by(self, *_args):
        return self

    def all(self):
        return [self.event]


class EventDB:
    def __init__(self, event):
        self.event = event

    def query(self, _model):
        return EventQuery(self.event)


def test_exact_current_source_check_satisfies_only_matching_parse_diagnostic():
    doc = document()
    projected = project_findings(old_run().findings, [doc], [event_with_proof(doc)], run_id=69,
                                 current_diagnostic_ids=[])
    finding = projected[0]
    assert finding['current_technical_condition'] == 'current_source_check_satisfied'
    assert finding['current_source_check']['historical_value_equality_claimed'] is False
    assert 'source' not in finding['current_source_check']
    assert finding['requires_resolution'] is False
    assert blocking_reason(finding) is None
    assert old_run().findings[0]['requires_resolution'] is True


def test_proof_is_rejected_when_current_value_source_hash_location_or_verification_changes():
    baseline = document()
    proof_event = event_with_proof(baseline)
    variants = [
        document(value='changed'),
        document(source={**SOURCE, 'bbox': [0.1, 0.1, 0.1, 0.2]}),
        document(source=None),
        document(receipt_sha='b' * 64),
        document(verification='needs_review'),
    ]
    for changed in variants:
        finding = project_findings(old_run().findings, [changed], [proof_event], run_id=69,
                                   current_diagnostic_ids=[])[0]
        assert 'current_technical_condition' not in finding
        assert blocking_reason(finding) == '原文定位或识别质量尚未满足，须核实后重新审核'


def test_projection_requires_exact_diagnostic_identity_and_cached_only_event():
    doc = document()
    valid_event = event_with_proof(doc)
    non_cached = SimpleNamespace(run_id=69, action='resolve_fields_ai',
        detail={**valid_event.detail, 'cached_only': False})
    other_run = SimpleNamespace(run_id=70, action='resolve_fields_ai', detail=valid_event.detail)
    business = {'finding_id': 'business-rule', 'rule_id': 'CGT_BANK_38', 'tier': 'business_c1',
                'status': 'fail', 'requires_resolution': True}
    projected = project_findings([*old_run().findings, business], [doc], [non_cached, other_run], run_id=69,
                                 current_diagnostic_ids=[])
    assert 'current_technical_condition' not in projected[0]
    assert projected[1] == business


def test_currently_reproduced_diagnostic_prevents_signing_or_consuming_proof():
    doc = document()
    checks = build_source_checks(old_run(), [doc], cached_only=True, current_diagnostic_ids=[FINDING_ID],
                                 document_ids=[73], field_keys=['cgt_field_5'])
    assert checks == []
    event = event_with_proof(doc)
    projected = project_findings(old_run().findings, [doc], [event], run_id=69,
                                 current_diagnostic_ids=[FINDING_ID])
    assert 'current_technical_condition' not in projected[0]


def test_verification_state_must_match_the_recorded_current_check():
    doc = document()
    proof_event = event_with_proof(doc)
    changed = document(verification='confirmed')
    projected = project_findings(old_run().findings, [changed], [proof_event], run_id=69,
                                 current_diagnostic_ids=[])
    assert 'current_technical_condition' not in projected[0]


def test_current_source_marker_does_not_bypass_independent_hard_gates():
    finding = {
        **old_run().findings[0],
        'current_technical_condition': 'current_source_check_satisfied',
        'requires_resolution': False,
    }
    assert blocking_reason({**finding, 'hard_rule_difference': True}) == (
        '原确定性失败与AI改判存在差异，须核实改判依据并留下处置记录')
    assert blocking_reason({**finding, 'automation_blocked': True}) == (
        '依赖字段尚未核验，须核实后重新审核')


def test_archive_unresolved_projection_accepts_findings_snapshot_with_run_identity():
    doc = document()
    unresolved_business = {
        'finding_id': 'business-unresolved', 'rule_id': 'CGT_BANK_38', 'tier': 'business_c1',
        'status': 'needs_review', 'requires_resolution': True,
    }
    disabled_by_current_configuration = {
        'finding_id': 'rule-now-disabled', 'rule_id': 'CGT_BANK_39', 'tier': 'business_c1',
        'status': 'needs_review', 'requires_resolution': True,
        'current_rule_configuration': {'enabled': False, 'applied': True},
    }
    archive_snapshot = SimpleNamespace(
        id=69, findings=[*old_run().findings, unresolved_business, disabled_by_current_configuration])
    task = SimpleNamespace(id=12, documents=[doc])
    unresolved = unresolved_findings(archive_snapshot, db=EventDB(event_with_proof(doc)), task=task)
    assert [item['finding_id'] for item in unresolved] == ['business-unresolved']
    assert archive_snapshot.findings[0]['requires_resolution'] is True

