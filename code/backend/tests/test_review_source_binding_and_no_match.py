"""Run-bound source and dependency regressions; no network, OCR or business writes."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from app.business_review.c1 import _annotate_evidence_refs
from app.business_review.rule_data_dependencies import DependencyUnavailable


class ReviewSourceBindingTests(unittest.TestCase):
    def document(self, path='uploads/old.pdf', sha='a' * 64):
        return {'doc_code': 'A', 'doc_id': 7, 'type_code': 'COMMERCIAL_CONTRACT',
                'pdf_file': path, 'source_sha256': sha, 'fields': {'amount': '10'},
                'source_context': {'source_sha256': sha, 'pages': [
                    {'page': 3, 'text': 'Pay ten dollars.', 'block_id': 'p3b1',
                     'method': 'pdf_text', 'bbox': [0, 0, 1, 1]}]}}

    def ref(self, **changes):
        return {'doc_code': 'A', 'text': 'Pay ten dollars.', 'page': 3, **changes}

    def test_real_quote_cannot_adopt_wrong_path_identity_or_model_box(self):
        ref = self.ref(pdf_file='uploads/B.pdf', doc_id=99, source_sha256='b' * 64,
                       bbox=[.1, .2, .3, .4], source={'pdf_file': 'uploads/B.pdf', 'doc_id': 99,
                                                    'page': 1, 'bbox': [0, 0, 1, 1]})
        original = deepcopy(ref)
        result = _annotate_evidence_refs([ref], [self.document()])[0]
        self.assertEqual(result['verification_status'], 'verified')
        self.assertEqual(result['source']['pdf_file'], 'uploads/old.pdf')
        self.assertEqual(result['source']['doc_id'], 7)
        self.assertEqual(result['source']['source_sha256'], 'a' * 64)
        self.assertEqual(result['source']['page'], 3)
        self.assertNotIn('bbox', result)
        self.assertNotIn('bbox', result['source'])  # even the full-page block is not a quote box
        self.assertEqual(json.loads(result['reported_locator_json'])['source'], original['source'])
        self.assertEqual(ref, original)

    def test_trusted_page_without_box_remains_readable(self):
        ref = self.ref()
        ref.pop('page')
        result = _annotate_evidence_refs([ref], [self.document()])[0]
        self.assertEqual(result['source']['page'], 3)
        self.assertNotIn('bbox', result['source'])
        self.assertNotIn('reported_locator_json', result)

    def test_saved_source_remains_old_original_after_same_code_is_replaced(self):
        docs = [self.document()]
        saved = _annotate_evidence_refs([self.ref()], docs)[0]
        docs[0].update(pdf_file='uploads/new.pdf', source_sha256='c' * 64)
        self.assertEqual(saved['source']['pdf_file'], 'uploads/old.pdf')
        self.assertEqual(saved['source']['source_sha256'], 'a' * 64)
        self.assertEqual(_annotate_evidence_refs([self.ref()], docs)[0]['source']['pdf_file'],
                         'uploads/new.pdf')

    def test_missing_authorized_file_does_not_offer_identity_for_latest_file_fallback(self):
        doc = self.document()
        doc.pop('pdf_file')
        result = _annotate_evidence_refs([self.ref(pdf_file='uploads/spoof.pdf')], [doc])[0]
        self.assertNotIn('pdf_file', result['source'])
        self.assertNotIn('doc_code', result['source'])
        self.assertNotIn('doc_id', result['source'])

    def test_unsupported_quote_has_only_authorized_file_without_page_or_box(self):
        result = _annotate_evidence_refs([self.ref(text='Invented text', pdf_file='uploads/B.pdf',
                                                  bbox=[0, 0, 1, 1])], [self.document()])[0]
        self.assertEqual(result['verification_status'], 'unverified')
        self.assertEqual(result['source']['pdf_file'], 'uploads/old.pdf')
        self.assertNotIn('page', result['source'])
        self.assertNotIn('page', result)
        self.assertNotIn('bbox', result)

    def test_visual_observation_cannot_leave_model_path_in_either_source(self):
        doc = self.document()
        doc['source_context']['visual_observations'] = [{
            'text': 'Marked option', 'page': 3, 'source_sha256': 'a' * 64,
            'image_sha256': 'd' * 64, 'method': 'vision_image', 'text_origin': 'model_transcription'}]
        result = _annotate_evidence_refs([self.ref(text='Marked option',
            source_kind='model_visual_observation', pdf_file='uploads/B.pdf', doc_id=99,
            bbox=[0, 0, 1, 1], source={'pdf_file': 'uploads/B.pdf'})], [doc])[0]
        self.assertEqual(result['verification_scope'], 'model_observation_record')
        self.assertEqual(result['source']['pdf_file'], 'uploads/old.pdf')
        self.assertEqual(result['source']['page'], 3)
        self.assertIsNone(result['bbox'])
        self.assertNotIn('bbox', result['source'])

    def test_external_excerpt_has_no_customer_original_path(self):
        ref = {'external_source_ref': 'KB-1', 'text': 'A listed party.', 'page': 4,
               'pdf_file': 'uploads/B.pdf', 'doc_id': 99, 'source': {'pdf_file': 'uploads/B.pdf'}}
        receipts = {'KB-1': {'excerpt': 'A listed party.', 'page': 4,
                             'source_url': 'https://example.test/approved.pdf'}}
        result = _annotate_evidence_refs([ref], [], receipts)[0]
        self.assertEqual(result['verification_status'], 'verified')
        self.assertEqual(result['source'], {})
        self.assertNotIn('pdf_file', result)
        self.assertEqual(result['source_url'], receipts['KB-1']['source_url'])

    def test_normal_model_result_keeps_real_risk_and_binds_top_and_subrule_sources(self):
        from app.business_review.c1 import C1Client, Question, decide
        ref = self.ref(pdf_file='uploads/B.pdf', bbox=[0, 0, 1, 1])
        model_item = {'id': 'r', 'status': 'fail', 'reason': 'Actual discrepancy',
                      'risk_level': 'high', 'risk_reason': 'Actual amount conflict',
                      'evidence_refs': [ref], 'subrule_results': [
                          {'seq': 1, 'status': 'fail', 'reason': 'Actual discrepancy', 'evidence_refs': [ref]}]}
        original = deepcopy(model_item)
        state = {'documents': [self.document()], 'rules': [{'rule_id': 'r',
            'source_definition': {'sub_rules': [{'seq': 1}]}}]}
        with patch('app.business_review.c1.run_business_analysis', return_value={'items': [model_item]}):
            row = decide(json.dumps(state), [Question('r', 'Compare')], C1Client())['items']['r']
        self.assertEqual(row['status'], 'fail')
        self.assertEqual(row['risk_level'], 'high')
        for refs in (row['evidence_refs'], row['subrule_results'][0]['evidence_refs']):
            self.assertEqual(refs[0]['source']['pdf_file'], 'uploads/old.pdf')
            self.assertNotIn('bbox', refs[0]['source'])
        self.assertEqual(model_item, original)

    def test_rule_review_transports_frozen_original_identity_from_task_snapshot(self):
        from app.business_review.c1 import C1Client
        from app.business_review.c1_rule_review import review_rules
        captured = []
        doc = NS(id=7, doc_code='A', type_code='PAYMENT_INSTRUCTION', pdf_file='uploads/old.pdf',
                 fields={'amount': '10', '_parsing': {'source_sha256': 'a' * 64}},
                 field_sources={}, field_verifications=[])
        findings = [{'finding_id': 'R17S01', 'rule_id': 'R17S01', 'rule_name': 'Amount',
                     'raw_status': 'warn', 'status': 'needs_review', 'evidence': []}]
        def capture(state, questions, client):
            captured.extend(deepcopy(client.authorized_documents))
            return {'items': {q.id: {'status': 'needs_review', 'reason': 'Synthetic gap'} for q in questions}}
        with patch('app.business_review.rule_settings.bind_rule_settings', return_value={}), \
             patch('app.business_review.service.input_fingerprint', return_value='synthetic'), \
             patch('app.business_review.service.case_customer_identity', return_value={}), \
             patch('app.business_review.c1_evidence.authorized_source_context', return_value={}), \
             patch('app.business_review.c1_rule_review.decide', side_effect=capture):
            review_rules(NS(id=1, documents=[doc]), findings, C1Client())
        self.assertEqual(captured[0]['pdf_file'], 'uploads/old.pdf')
        self.assertEqual(captured[0]['doc_id'], 7)
        self.assertEqual(captured[0]['source_sha256'], 'a' * 64)


class DependencyNoMatchTests(unittest.TestCase):
    def review(self, statuses):
        from app.business_review.c1_workflow import run_c1
        findings = [{'finding_id': 'R17S01', 'rule_id': 'R17S01', 'rule_name': 'Synthetic',
                     'raw_status': 'warn', 'status': 'needs_review', 'evidence': []}]
        binding = {'skip_ai': False, 'data_dependencies': [
            {'document_id': f'doc-{i}', 'content_sha256': 'a' * 64} for i in range(len(statuses))]}
        responses = []
        for index, status in enumerate(statuses):
            if status == 'loaded':
                responses.append({'document_id': f'doc-{index}', 'content_sha256': 'a' * 64,
                                  'title': 'Approved', 'status': status, 'passages': []})
            else:
                responses.append(DependencyUnavailable('No evidence' if status == 'no_match'
                                                       else 'Service failed', status=status))
        with patch('app.business_review.rule_settings.bind_rule_settings', return_value={'R17S01': binding}), \
             patch('app.business_review.rule_data_dependencies.load_rule_data_dependency', side_effect=responses), \
             patch('app.business_review.service.input_fingerprint', return_value='synthetic'), \
             patch('app.business_review.service.case_customer_identity', return_value={}), \
             patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1.run_business_analysis', side_effect=AssertionError('No model')) as model:
            decision = run_c1(NS(id=1, documents=[]), findings, lambda _: False)
        model.assert_not_called()
        return findings[0], decision

    def test_no_match_is_unfinished_evidence_gap_without_technical_failure(self):
        from app.business_review.completion_gate import blocking_reason
        from app.business_review.review_summary import summary_section
        from app.business_review.service import refresh_run_status
        for statuses in (['no_match'], ['loaded', 'no_match'], ['no_match', 'no_match']):
            with self.subTest(statuses=statuses):
                finding, decision = self.review(statuses)
                row = finding['c1_review']
                self.assertNotIn('service_error', row)
                self.assertEqual(row['route'], 'rule_data_dependency_no_match')
                self.assertEqual(row['execution_status'], 'not_run')
                self.assertEqual(row['review_issue'], 'missing_evidence')
                self.assertEqual(finding['status'], 'needs_review')
                self.assertTrue(finding['requires_resolution'])
                self.assertEqual([r['status'] for r in finding['data_dependency_receipts']], statuses)
                self.assertEqual(decision['status'], 'partial')
                self.assertEqual(decision['executed_nodes'], 0)
                self.assertEqual(decision['decided_nodes'], 0)
                self.assertEqual(decision['unknown_nodes'], 1)
                self.assertFalse(decision['retryable'])
                self.assertEqual(decision['skipped'][0]['code'], 'rule_data_dependency_no_match')
                self.assertEqual(summary_section([finding])['technical_count'], 0)
                self.assertTrue(summary_section([finding])['items'])
                # Acknowledgement cannot make an unexecuted evidence check complete.
                finding['resolution'] = {'action': 'acknowledge'}
                self.assertIsNotNone(blocking_reason(finding))
                run = NS(findings=[finding], decision_model=decision)
                refresh_run_status(run)
                self.assertEqual(run.status, 'needs_review')

    def test_service_failure_and_mixed_dependencies_stay_technical(self):
        from app.business_review.review_summary import summary_section
        for statuses in (['unavailable'], ['loaded', 'unavailable'], ['no_match', 'unavailable']):
            with self.subTest(statuses=statuses):
                finding, decision = self.review(statuses)
                row = finding['c1_review']
                self.assertEqual(row['service_error'], 'rule_data_dependency_unavailable')
                self.assertEqual(row['route'], 'rule_data_dependency_unavailable')
                self.assertEqual([r['status'] for r in finding['data_dependency_receipts']], statuses)
                self.assertEqual(decision['status'], 'partial')
                self.assertTrue(decision['retryable'])
                self.assertEqual(decision['skipped'][0]['code'], 'rule_data_dependency_unavailable')
                self.assertEqual(summary_section([finding])['technical_count'], 1)

    def test_run_c1_skip_summary_distinguishes_disabled_not_run_and_diagnostic(self):
        from app.business_review.c1_workflow import run_c1
        for route in ('rule_settings_disabled', None):
            with self.subTest(route=route):
                row = {'status': 'needs_review', 'stage': 'skipped', 'execution_status': 'not_run',
                       'route': route, 'reason': 'Not executed'}
                findings = [{'finding_id': 'R17S01', 'rule_id': 'R17S01', 'c1_review': row},
                            {'finding_id': 'PARSING_READY', 'rule_id': 'PARSING_READY', 'tier': 'parse_quality'}]
                with patch('app.business_review.rule_settings.bind_rule_settings',
                           return_value={'R17S01': {'skip_ai': True}}), \
                     patch('app.business_review.service.input_fingerprint', return_value='synthetic'), \
                     patch('app.business_review.service.case_customer_identity', return_value={}), \
                     patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
                     patch('app.business_review.c1.run_business_analysis', side_effect=AssertionError('No model')):
                    decision = run_c1(NS(id=1, documents=[]), findings, lambda _: False)
                skipped = {entry['finding_id']: entry['code'] for entry in decision['skipped']}
                self.assertEqual(skipped['R17S01'], route or 'not_run')
                self.assertEqual(skipped['PARSING_READY'], 'diagnostic')
                self.assertEqual(decision['executed_nodes'], 0)


if __name__ == '__main__':
    unittest.main()
