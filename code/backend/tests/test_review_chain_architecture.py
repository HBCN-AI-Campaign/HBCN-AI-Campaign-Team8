"""Offline fault injection for review input/version boundaries and continuation."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.business_review.c1 import C1Client, VERSION
from app.business_review.incremental import basis, batch_rule_dependencies, code_version
from app.business_review.service import evaluate_review, input_fingerprint
from app.rule_engine.runner import run_all
from app.rule_engine.base import RULES, RuleResult, Status


def document(code, kind, fields):
    return SimpleNamespace(id=1 if code == 'DD' else 2, doc_code=code, type_code=kind,
        fields=fields, field_sources={}, pdf_file=None, field_verifications=[])


class ReviewChainArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.task = SimpleNamespace(id=1, task_code='SYNTHETIC-CHAIN', borrower='Fixture',
            drawdown_currency='USD', drawdown_amount=None, documents=[
                document('DD', 'DRAWDOWN_INSTRUCTION', {'currency': 'USD'}),
                document('PAY', 'PAYMENT_INSTRUCTION', {'currency': 'USD'})])
        self.finding = {'finding_id': 'R07S01', 'rule_id': 'R07S01', 'status': 'pass', 'raw_status': 'pass'}

    def test_ai_reuse_basis_tracks_only_declared_material_group(self):
        before = basis(self.task, self.finding, 'fixture-code', {})
        self.task.documents[1].fields['currency'] = 'EUR'
        after = basis(self.task, self.finding, 'fixture-code', {})
        self.assertEqual(before['hash'], after['hash'])
        self.assertEqual(before['scope'], 'associated_batch')
        self.assertEqual(before['document_codes'], ['DD'])

    def test_snapshot_free_batch_dependencies_include_peer_result(self):
        peer = {**self.finding, 'finding_id': 'R08S01', 'rule_id': 'R08S01'}
        before = batch_rule_dependencies([self.finding, peer], None)
        first = basis(self.task, self.finding, 'fixture-code', {},
                      batch_dependencies=before[self.finding['finding_id']])
        peer['status'] = 'fail'
        after = batch_rule_dependencies([self.finding, peer], None)
        second = basis(self.task, self.finding, 'fixture-code', {},
                       batch_dependencies=after[self.finding['finding_id']])
        self.assertNotEqual(first['hash'], second['hash'])
        self.assertEqual(first['document_codes'], ['DD'])

    @staticmethod
    def _scoped_trace(*, doc_code=None):
        reads, queries = [], []
        if doc_code:
            reads = [{'delivery': 'query', 'match_count': 0, 'source_refs': []}]
            queries = [{'input': {'query': 'absent', 'doc_code': doc_code},
                        'result_sha256': 'b' * 64, 'match_count': 0,
                        'start': 0, 'next_start': None, 'source_refs': []}]
        return [{'route': 'opencode-sdk', 'evidence_scope': 'batch_visible_plus_authorized_task',
                 'model_input_sha256': 'a' * 64, 'evidence_reads': reads,
                 'evidence_query_receipts': queries}]

    def test_unrelated_document_edit_reuses_scoped_result_and_disposition(self):
        result = RuleResult('R07S01', 'Synthetic comparison', 'A', Status.PASS, why='Synthetic input')
        result.rule_no, result.sub_no = 7, 1
        def decide(state, questions, client):
            return {'items': {q.id: {'status': 'needs_review', 'reason': 'Scoped evidence gap',
                'trace': self._scoped_trace(doc_code='DD')} for q in questions}}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide):
            first, decision = evaluate_review(self.task, [result])
        self.assertEqual(first[0]['c1_reuse_receipt']['policy'], 1)
        first[0]['resolution'] = {'actor_id': 3, 'action': 'acknowledge', 'reason': ''}
        previous = SimpleNamespace(id=1, input_hash='previous', findings=copy.deepcopy(first), decision_model=decision)
        self.task.documents[1].fields['currency'] = 'EUR'
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide) as sdk:
            current, model = evaluate_review(self.task, [result], previous_run=previous)
        sdk.assert_not_called()
        self.assertEqual(model['reused_rule_ids'], ['R07S01'])
        self.assertEqual(current[0]['resolution'], first[0]['resolution'])
        self.assertEqual(current[0]['initial_review_basis']['task_version'], input_fingerprint(self.task))
        self.assertEqual(current[0]['reused_from_task_version'],
                         first[0]['initial_review_basis']['task_version'])

    def test_query_of_other_document_prevents_local_reuse(self):
        result = RuleResult('R07S01', 'Synthetic comparison', 'A', Status.PASS, why='Synthetic input')
        result.rule_no, result.sub_no = 7, 1
        def decide(state, questions, client):
            return {'items': {q.id: {'status': 'needs_review', 'reason': 'Queried other source',
                'trace': self._scoped_trace(doc_code='PAY')} for q in questions}}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide):
            first, decision = evaluate_review(self.task, [result])
        self.assertNotIn('c1_reuse_receipt', first[0])
        previous = SimpleNamespace(id=1, input_hash='previous', findings=copy.deepcopy(first), decision_model=decision)
        self.task.documents[1].fields['currency'] = 'EUR'
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide) as sdk:
            current, model = evaluate_review(self.task, [result], previous_run=previous)
        sdk.assert_called_once()
        self.assertEqual(model['reused_rule_ids'], [])

    def test_capacity_events_preserve_unaffected_rule_reuse_after_other_material_edit(self):
        result = RuleResult('R07S01', 'Synthetic comparison', 'A', Status.PASS, why='Synthetic input')
        result.rule_no, result.sub_no = 7, 1
        scheduling = [
            {'route': 'opencode-sdk', 'runtime_event': 'admission', 'wait_seconds': 2.5,
             'capacity': 8, 'active': 4},
            {'runtime_event': 'capacity_wait', 'rejections': 1, 'seconds': 2.0},
        ]
        trace = [*scheduling, *self._scoped_trace(doc_code='DD')]
        def decide(state, questions, client):
            return {'items': {q.id: {'status': 'needs_review', 'reason': 'Scoped evidence gap',
                'trace': copy.deepcopy(trace)} for q in questions}}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide):
            first, decision = evaluate_review(self.task, [result])
        self.assertEqual(first[0]['c1_reuse_receipt']['policy'], 1)
        self.assertEqual(len(first[0]['c1_reuse_receipt']['models']), 1)
        self.assertEqual(first[0]['c1_review']['trace'], trace)
        previous = SimpleNamespace(id=1, input_hash='previous', findings=copy.deepcopy(first),
                                   decision_model=decision)
        self.task.documents[1].fields['currency'] = 'EUR'
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide) as sdk:
            current, model = evaluate_review(self.task, [result], previous_run=previous)
        sdk.assert_not_called()
        self.assertEqual(model['reused_rule_ids'], ['R07S01'])
        self.assertEqual(current[0]['c1_review']['trace'], trace)

    def test_c1_keeps_full_authorized_evidence_outside_visible_batch(self):
        result = RuleResult('R07S01', 'Synthetic comparison', 'A', Status.PASS, why='Synthetic input')
        result.rule_no, result.sub_no = 7, 1
        def submit(operation, payload, *, model):
            self.assertEqual(operation, 'rule_review')
            self.assertNotIn('documents', payload)
            self.assertEqual(payload['visible_document_codes'], ['DD'])
            self.assertEqual([doc['doc_code'] for doc in payload['authorized_evidence']['documents']], ['DD', 'PAY'])
            return {'items': [{'id': item['id'], 'status': 'needs_review', 'reason': 'Synthetic gap'}
                              for item in payload['items']]}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1.run_business_analysis', side_effect=submit) as sdk:
            evaluate_review(self.task, [result])
        sdk.assert_called_once()

    def test_zero_hit_query_is_invalidated_when_its_document_changes(self):
        result = RuleResult('R07S01', 'Synthetic comparison', 'A', Status.PASS, why='Synthetic input')
        result.rule_no, result.sub_no = 7, 1
        def decide(state, questions, client):
            return {'items': {q.id: {'status': 'needs_review', 'reason': 'Zero hit',
                'trace': self._scoped_trace(doc_code='DD')} for q in questions}}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide):
            first, decision = evaluate_review(self.task, [result])
        previous = SimpleNamespace(id=1, input_hash='previous', findings=copy.deepcopy(first), decision_model=decision)
        self.task.documents[0].field_sources = {'currency': {'page': 1, 'text': 'absent now exists'}}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide) as sdk:
            current, model = evaluate_review(self.task, [result], previous_run=previous)
        sdk.assert_called_once()
        self.assertEqual(model['reused_rule_ids'], [])

    def test_external_or_unknown_tool_reads_require_fresh_execution_even_on_same_task(self):
        from app.business_review.c1_rule_review import _can_reuse_c1, _scoped_reuse_receipt
        for extra in (
            {'runtime_event': 'tool', 'name': 'rag_search', 'status': 'completed'},
            {'runtime_event': 'tool', 'name': 'unknown', 'status': 'completed'},
            {'runtime_event': 'tool', 'name': 'read_authorized_evidence', 'status': 'failed'},
            {'runtime_event': 'external_source_receipts', 'lookups': [{'status': 'completed', 'passage_count': 0}]},
        ):
            with self.subTest(extra=extra):
                row = {'trace': [
                    {'runtime_event': 'admission', 'wait_seconds': 0},
                    *self._scoped_trace(), extra,
                    {'runtime_event': 'capacity_wait', 'rejections': 1, 'seconds': 2}]}
                finding = {**self.finding, 'reuse_basis': {'hash': 'fixture', 'document_codes': ['DD']}}
                self.assertIsNone(_scoped_reuse_receipt(row, finding, 'same'))
                self.assertFalse(_can_reuse_c1({'c1_review': row,
                    'initial_review_basis': {'task_version': 'same'}}, finding, 'same'))

    def test_offset_and_incomplete_read_receipts_cannot_authorize_local_reuse(self):
        from app.business_review.c1_rule_review import _scoped_reuse_receipt
        finding = {**self.finding, 'reuse_basis': {'hash': 'fixture', 'document_codes': ['DD']}}
        for trace in (
            [],
            [{'route': 'opencode-sdk', 'model_input_sha256': 'a' * 64}],
            [{**self._scoped_trace()[0], 'evidence_reads': [{'delivery': 'sliced'}]}],
            [{**self._scoped_trace(doc_code='DD')[0], 'evidence_query_receipts': []}],
        ):
            with self.subTest(trace=trace):
                self.assertIsNone(_scoped_reuse_receipt({'trace': trace}, finding, 'same'))

    def test_diagnostic_reuse_still_depends_only_on_its_own_source(self):
        diagnostic = {**self.finding, 'tier': 'parse_quality', 'evidence': [['source', 'DD']]}
        before = basis(self.task, diagnostic, 'fixture-code', {})
        self.task.documents[1].fields['currency'] = 'EUR'
        self.assertEqual(before['hash'], basis(self.task, diagnostic, 'fixture-code', {})['hash'])

    def test_adapter_and_sdk_contract_changes_invalidate_existing_execution_identity(self):
        version = code_version()
        original = Path.read_bytes
        targets = ['database/material/field_source_context.json',
                   'code/backend/app/assistant_business.py',
                   'code/assistant-runtime/src/model-config.ts',
                   'code/assistant-runtime/src/business-result.ts',
                   'code/assistant-runtime/src/index.ts']
        for target in targets:
            with self.subTest(target=target):
                def changed(path):
                    content = original(path)
                    return content + b'\n# synthetic code change' if path.as_posix().endswith(target) else content
                with patch.object(Path, 'read_bytes', changed):
                    self.assertNotEqual(code_version(), version)

    def test_test_only_changes_do_not_invalidate_paid_review_results(self):
        original = Path.read_bytes
        version = code_version()
        def changed(path):
            content = original(path)
            return content + b'\n// test change' if path.name.endswith('.test.ts') else content
        with patch.object(Path, 'read_bytes', changed):
            self.assertEqual(code_version(), version)

    def test_one_deterministic_error_continues_remaining_rules_and_enters_ai(self):
        failed_rule = RULES[0]
        with patch.object(failed_rule, 'evaluate', side_effect=ValueError('PRIVATE_SYNTHETIC_VALUE')):
            results = run_all(self.task.documents)
        numbered = [r for r in results if r.rule_no]
        self.assertEqual(len(numbered), 86)
        failed = next(r for r in numbered if r.rule_id == failed_rule.id)
        self.assertEqual(failed.status, Status.WARN)
        self.assertIn('ValueError', failed.why)
        self.assertNotIn('PRIVATE_SYNTHETIC_VALUE', failed.why)
        captured = []
        def decide(state, questions, client):
            captured.extend(q.id for q in questions)
            return {'items': {q.id: {'status': 'needs_review', 'reason': 'Synthetic analysis'} for q in questions}}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide):
            findings, _ = evaluate_review(self.task, results)
        # Payment-scoped findings keep their instance IDs in SDK questions.
        # Check both instance delivery and original rule coverage.
        numbered_ids = {r.rule_id for r in numbered}
        self.assertCountEqual(captured, [f['finding_id'] for f in findings
                                         if f.get('rule_id') in numbered_ids])
        self.assertCountEqual([item.split('__', 1)[0] for item in captured],
                              [r.rule_id for r in numbered])
        self.assertEqual(next(f for f in findings if f['rule_id'] == failed_rule.id)['raw_status'], 'warn')

    def test_changed_full_case_input_reexecutes_saved_ai_and_keeps_disposition_history(self):
        result = RuleResult('R07S01', 'Synthetic comparison', 'A', Status.PASS, why='Synthetic input')
        result.rule_no, result.sub_no = 7, 1
        def decide(state, questions, client):
            return {'items': {q.id: {'status': 'needs_review', 'reason': 'Saved analysis'} for q in questions}}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide):
            first, decision = evaluate_review(self.task, [result])
        first[0]['resolution'] = {'actor_id': 3, 'action': 'acknowledge', 'reason': ''}
        previous = SimpleNamespace(id=1, input_hash='fixture', findings=copy.deepcopy(first), decision_model=decision)
        self.task.documents[1].fields['currency'] = 'EUR'
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_rule_review.decide', side_effect=decide) as sdk:
            current, model = evaluate_review(self.task, [result], previous_run=previous)
        sdk.assert_called_once()
        self.assertEqual(model['reused_rule_ids'], [])
        self.assertIsNone(current[0].get('resolution'))
        self.assertEqual(current[0]['previous_resolution'], first[0]['resolution'])
        self.assertTrue(current[0]['resolution_review_required'])

    def test_all_86_rules_run_save_and_replay_without_duplicate_ai_calls(self):
        from tests.test_business_review_subtraction import SnapshotReviewTests
        from app import models
        from app.business_review.orchestration import run_and_persist
        fixture = SnapshotReviewTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        def submit(operation, payload, *, model):
            self.assertEqual(operation, 'rule_review')
            self.assertEqual(model, 'deepseek-v4.1-flash')
            return {'items': [{'id': item['id'], 'status': 'needs_review',
                'review_issue': 'missing_evidence', 'reason': 'Synthetic evidence gap',
                'subrule_results': [{'seq': sub['seq'], 'status': 'needs_review',
                    'reason': 'Synthetic evidence gap'} for sub in
                    item['rule_result']['source_definition']['sub_rules']]}
                for item in payload['items']]}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1.run_business_analysis', side_effect=submit) as sdk:
            run_and_persist(fixture.db, fixture.task)
            fixture.db.commit()
            self.assertEqual(sum(len(call.args[1]['items']) for call in sdk.call_args_list), 86)
            self.assertGreater(sdk.call_count, 0)
            first = fixture.db.query(models.BusinessReviewRun).order_by(models.BusinessReviewRun.id.desc()).first()
            self.assertEqual(len([f for f in first.findings if f.get('rule_no')]), 86)
            self.assertFalse(first.decision_model['retryable'])
            sdk.reset_mock()
            run_and_persist(fixture.db, fixture.task)
            fixture.db.commit()
            sdk.assert_not_called()
        second = fixture.db.query(models.BusinessReviewRun).order_by(models.BusinessReviewRun.id.desc()).first()
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(len(second.decision_model['reused_rule_ids']), 86)
        self.assertEqual(fixture.db.query(models.CheckResult).filter(models.CheckResult.rule_no > 0).count(), 86)
