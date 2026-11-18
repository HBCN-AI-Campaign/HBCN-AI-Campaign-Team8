from copy import deepcopy
from datetime import date
from types import SimpleNamespace
import unittest

from app.business_review.adapter import snapshot_from_task
from app.business_review.contracts import Evidence,Snapshot
from app.business_review.facility import assess_facility
from app.business_review.rules import evaluate


def row(values,page):
    return dict(value=deepcopy(values),status="accepted",issues=[],cells={key:dict(value=value,issues=[],
        sources=[dict(page=page,bbox=[.1,.2,.8,.25],text=str(value),score=.99)]) for key,value in values.items()})


def fixture():
    def field(key,value,rows=None):
        return dict(key=key,value=deepcopy(value),status="accepted",confidence=.99,
            source=dict(page=1,quote=str(value)),**({"row_results":deepcopy(rows)} if rows else {}))
    borrowers=[dict(name="ALPHA COMPANY",short_name="ALPHA",name_local="甲公司")]
    allocations=[dict(borrower_name="ALPHA",facility_name="Revolving Loan",amount="1000.01",currency="USD")]
    limits=[dict(facility_name="Revolving Loan",amount="6000",currency="USD")]
    receipt=[dict(doc_code="F1",type_code="FACILITY_LETTER",source_sha256="a"*64,pdf_file="uploads/fol.pdf",issues=[],fields=[
        field("borrowers",borrowers,[row(borrowers[0],2)]),field("borrower_allocations",allocations,[row(allocations[0],8)]),
        field("facility_limits",limits,[row(limits[0],3)]),field("allowed_currencies",["USD"])]),
        dict(doc_code="D1",type_code="DRAWDOWN_INSTRUCTION",source_sha256="b"*64,pdf_file="uploads/dd.pdf",issues=[],fields=[
            field("borrower","甲公司"),field("facility","Revolving Loan"),field("currency","USD"),field("amount","1000.00")])]
    docs=[SimpleNamespace(doc_code=d["doc_code"],type_code=d["type_code"],pdf_file=d["pdf_file"],field_sources={},
        fields={f["key"]:deepcopy(f["value"]) for f in d["fields"]}) for d in receipt]
    task=SimpleNamespace(task_code="SYNTHETIC-FACILITY",borrower="甲公司",drawdown_currency="USD",drawdown_amount="1000.00",documents=docs)
    return task,receipt


def prepare(task,receipt):
    parsed={(d["pdf_file"],f["key"]):dict(value=f["value"],source={**f["source"],"confidence":f["confidence"]})
        for d in receipt for f in d["fields"] if f["status"]=="accepted"}
    snapshot=snapshot_from_task(task,date(2026,10,12),parsed=parsed)
    snapshot.facility_assessment=assess_facility(task,receipt,snapshot)
    return snapshot


class BusinessFacilityTests(unittest.TestCase):
    def test_live_assessment_uses_case_names_even_when_drawdown_has_no_name(self):
        task,receipt=fixture()
        task.customer_name_zh='甲公司';task.customer_name_en='ALPHA COMPANY'
        task.borrower='display only'
        task.documents[1].fields['borrower']=None
        receipt[1]['fields'][0].update(value=None,status='missing')
        context=prepare(task,receipt).facility_assessment
        self.assertEqual(context.status,'ready')
        self.assertEqual(context.borrower,'ALPHA COMPANY')
        self.assertFalse(any('提款指令借款人尚未核实' in text for text in context.issues))

    def test_registered_alias_and_allocation_use_exact_decimal_and_cite_each_page(self):
        task,receipt=fixture();snapshot=prepare(task,receipt)
        context=snapshot.facility_assessment
        self.assertEqual(context.status,"ready")
        finding=next(f for f in evaluate(snapshot) if f.id=="A08")
        self.assertEqual(finding.status,"pass")
        self.assertIn("1000.01",finding.reason)
        self.assertIn("非实时可用余额",finding.reason)
        self.assertTrue({2,3,8}.issubset({e.page for e in finding.evidence}))
        self.assertEqual(Snapshot.model_validate_json(snapshot.model_dump_json()).digest,snapshot.digest)

    def test_cent_above_allocation_fails_even_when_group_limit_is_larger(self):
        task,receipt=fixture();task.drawdown_amount="1000.02"
        task.documents[1].fields["amount"]="1000.02";receipt[1]["fields"][-1]["value"]="1000.02"
        finding=next(f for f in evaluate(prepare(task,receipt)) if f.id=="A08")
        self.assertEqual(finding.status,"fail")
        self.assertIn("1000.01",finding.reason)

    def test_task_metadata_and_drawdown_facts_cannot_diverge(self):
        for key,value in [("borrower","OTHER COMPANY"),("drawdown_currency","CNY"),("drawdown_amount","999")]:
            with self.subTest(key=key):
                task,receipt=fixture();setattr(task,key,value)
                self.assertEqual(prepare(task,receipt).facility_assessment.status,"needs_review")

    def test_missing_or_low_quality_cell_cannot_be_rescued_by_collection_confidence(self):
        for change in ("low","missing","wrong","bbox"):
            with self.subTest(change=change):
                task,receipt=fixture()
                cell=receipt[0]["fields"][1]["row_results"][0]["cells"]["amount"]
                if change=="low":cell["sources"][0]["score"]=.89
                elif change=="missing":cell["sources"]=[]
                elif change=="wrong":cell["value"]="6000"
                else:cell["sources"][0]["bbox"]=[0,0,4,5]
                snapshot=prepare(task,receipt)
                self.assertEqual(snapshot.facility_assessment.status,"needs_review")
                self.assertEqual(next(f for f in evaluate(snapshot) if f.id=="A08").status,"pending")

    def test_incomplete_register_does_not_allow_selecting_the_one_clean_row(self):
        task,receipt=fixture();field=receipt[0]["fields"][1]
        field["status"]="needs_review"
        self.assertEqual(prepare(task,receipt).facility_assessment.status,"needs_review")

    def test_changed_current_collection_cannot_reuse_old_row_sources(self):
        task,receipt=fixture()
        task.documents[0].fields["borrower_allocations"][0]["amount"]="9000"
        self.assertEqual(prepare(task,receipt).facility_assessment.status,"needs_review")

    def test_missing_current_receipt_cannot_fall_back_to_legacy_scalar_limit(self):
        task,receipt=fixture();snapshot=prepare(task,receipt)
        result=assess_facility(task,[],snapshot)
        self.assertEqual(result.status,"needs_review")
        self.assertIn("有效解析回执",result.issues[0])

    def test_operator_selection_cannot_force_unregistered_translation_to_pass(self):
        task,receipt=fixture()
        task.documents[1].fields["facility"]="循环贷款";receipt[1]["fields"][1]["value"]="循环贷款"
        task.documents[0].fields["_parsing"]={"facility_context":{"selection":{"borrower_id":"a"*64,"allocation_id":"b"*64,"reason":"人工手选"}}}
        context=prepare(task,receipt).facility_assessment
        self.assertEqual(context.status,"needs_review")
        self.assertIsNotNone(context.proposal_digest)
        self.assertTrue(any("手选" in issue for issue in context.issues))

    def test_current_proposal_change_changes_snapshot_digest(self):
        task,receipt=fixture();before=prepare(task,receipt).digest
        task.documents[0].fields["_parsing"]={"facility_context":{"selection":{"borrower_id":"a"*64,"allocation_id":"b"*64,"reason":"核实理由"}}}
        self.assertNotEqual(prepare(task,receipt).digest,before)

    def test_group_conflicts_and_cross_currency_are_pending(self):
        for change in ("group","currency","document"):
            with self.subTest(change=change):
                task,receipt=fixture()
                if change=="group":receipt[0]["fields"][2]["row_results"].append(deepcopy(receipt[0]["fields"][2]["row_results"][0]))
                elif change=="currency":
                    receipt[1]["fields"][2]["value"]="CNY";task.documents[1].fields["currency"]="CNY";task.drawdown_currency="CNY"
                else:receipt[0]["issues"]=[{"code":"PAGE_INCOMPLETE"}]
                self.assertEqual(prepare(task,receipt).facility_assessment.status,"needs_review")

    def test_malformed_operator_metadata_cannot_crash_or_authorize_a_limit(self):
        for metadata in ("invalid",{"facility_context":[]},{"facility_context":{"selection":"invalid"}},
                         {"facility_context":{"selection":{}}}):
            with self.subTest(metadata=metadata):
                task,receipt=fixture();task.documents[0].fields["_parsing"]=metadata
                context=prepare(task,receipt).facility_assessment
                self.assertEqual(context.status,"needs_review")
                self.assertIsNotNone(context.proposal_digest)

    def test_malformed_cell_map_is_pending_instead_of_a_server_error(self):
        task,receipt=fixture();receipt[0]["fields"][1]["row_results"][0]["cells"]="invalid"
        self.assertEqual(prepare(task,receipt).facility_assessment.status,"needs_review")

    def test_malformed_row_values_cannot_reach_the_association_analyzer(self):
        for value in ("invalid",["invalid"],False,None):
            with self.subTest(value=value):
                task,receipt=fixture();receipt[0]["fields"][1]["row_results"][0]["value"]=value
                self.assertEqual(prepare(task,receipt).facility_assessment.status,"needs_review")
