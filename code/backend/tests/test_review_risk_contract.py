"""Offline risk metadata contract on the current SDK-first review path."""
import json
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.assistant_business import _normalize
from app.business_review.c1 import C1Client, Question, VERSION, decide
from app.business_review.c1_rule_review import review_rules
from app.business_review.read_projection import review_for_display
from app.business_review.service import (
    create_review_run, evaluate_review, input_fingerprint, record_resolution, run_response,
)
from app.database import Base
from app.rule_engine.base import RuleResult, Status


class RiskContractTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.db = Session(self.engine)
        self.addCleanup(self.db.close)
        self.task = models.ReviewTask(task_code='RISK-OFFLINE', borrower='Synthetic borrower',
            drawdown_currency='USD', drawdown_amount='100', status=models.TaskStatus.TO_RECHECK)
        self.doc = models.Document(doc_code='DD-1', type_code=models.DocumentType.DRAWDOWN_INSTRUCTION,
            fields={'amount': '100', 'purpose': 'Goods'}, field_sources={
                'amount': {'page': 1, 'bbox': [.1, .1, .3, .3], 'text': 'Amount 100'},
                'purpose': {'page': 1, 'bbox': [.4, .1, .8, .3], 'text': 'Goods'},
            })
        self.task.documents = [self.doc]
        self.db.add(self.task)
        self.db.flush()

    def receipt(self, payload, items):
        # The production adapter validates and serializes this same Pydantic DTO.
        return _normalize('rule_review', payload, {'items': items}, [])

    def rule(self, rule_id, status=Status.WARN):
        return RuleResult(rule_id, rule_id, 'A', status, why='Synthetic source comparison')

    def finding(self, rule_id):
        return {'finding_id': rule_id, 'rule_id': rule_id, 'rule_name': rule_id,
                'raw_status': 'warn', 'status': 'needs_review', 'why': 'Synthetic input'}

    def test_sdk_dto_risk_and_exact_fields_survive_persistence_and_read_projection(self):
        ref = {'doc_code': 'DD-1', 'field_key': 'amount', 'page': 1, 'text': 'Amount 100'}
        cases = [
            ('RISK_HIGH', 'pass', .98, 'high', '金额影响重大'),
            ('RISK_LOW', 'fail', .02, 'low', '不一致但影响有限'),
            ('RISK_MEDIUM', 'needs_review', .5, 'medium', '还缺一项依据'),
            ('RISK_UNKNOWN', 'pass', .99, None, None),
        ]

        def sdk(operation, payload, *, model):
            self.assertEqual((operation, model), ('rule_review', 'deepseek-v4.1-flash'))
            self.assertEqual(payload['documents'][0]['doc_id'], self.doc.id)
            items = []
            for rule_id, status, confidence, risk, risk_reason in cases:
                item = {'id': rule_id, 'status': status, 'confidence': confidence,
                        'reason': '仅供离线契约验证',
                        'evidence_refs': [ref] if status != 'needs_review' else []}
                if risk is not None:
                    item.update(risk_level=risk, risk_reason=risk_reason)
                if rule_id == 'RISK_HIGH':
                    item['related_fields'] = [
                        {'doc_id': self.doc.id, 'field_key': 'amount'},
                        {'doc_id': self.doc.id, 'field_key': 'amount'},
                        {'doc_id': self.doc.id + 999, 'field_key': 'amount'},
                        {'doc_id': self.doc.id, 'field_key': 'not_a_field'},
                        {'doc_id': True, 'field_key': 'amount'},
                    ]
                items.append(item)
            return self.receipt(payload, items)

        results = [self.rule(key) for key, *_ in cases]
        with (patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True),
              patch('app.business_review.c1.run_business_analysis', side_effect=sdk) as execute):
            evaluation = evaluate_review(self.task, results)
        execute.assert_called_once()
        run = create_review_run(self.db, self.task, results=results, evaluation=evaluation)
        self.db.commit()
        run_id = run.id
        self.db.expire_all()
        stored = self.db.get(models.BusinessReviewRun, run_id)
        shown = run_response(review_for_display(self.db, self.task.id), self.task)
        self.assertTrue(shown['is_current'])
        self.assertEqual(shown['run_id'], run_id)
        self.assertEqual(shown['input_hash'], stored.input_hash)
        by_id = {row['finding_id']: row for row in shown['findings']}
        for rule_id, status, confidence, risk, risk_reason in cases:
            row = by_id[rule_id]
            self.assertEqual((row['status'], row['confidence']), (status, confidence))
            self.assertEqual((row['risk_level'], row['risk_reason']), (risk, risk_reason))
            self.assertEqual(row['c1_review']['risk_level'], risk)
            self.assertEqual(next(f for f in stored.findings if f['finding_id'] == rule_id)['risk_level'], risk)
        self.assertEqual(by_id['RISK_HIGH']['related_fields'],
                         [{'doc_id': self.doc.id, 'field_key': 'amount'}])
        self.assertEqual(by_id['RISK_UNKNOWN']['related_fields'], [])
        self.assertEqual(by_id['RISK_UNKNOWN']['risk_level'], None)

        actor = models.User(username='risk-reviewer', display_name='Reviewer',
                            hashed_password='unused', role=models.Role.REVIEWER)
        self.db.add(actor)
        self.db.commit()
        recorded = record_resolution(self.db, self.task, stored, finding_id='RISK_MEDIUM',
                                     action='acknowledge', reason='', actor=actor)
        self.db.commit()
        self.assertEqual((recorded['risk_level'], recorded['risk_reason']),
                         ('medium', '还缺一项依据'))
        self.assertEqual(next(f for f in stored.findings if f['finding_id'] == 'RISK_MEDIUM')['risk_level'],
                         'medium')

    def test_invalid_dto_and_technical_failure_never_infer_risk(self):
        state = json.dumps({'task_id': self.task.id, 'task_version': input_fingerprint(self.task),
                            'documents': [{'doc_id': self.doc.id, 'doc_code': 'DD-1',
                                           'fields': {'amount': '100'}}]})

        def sdk(operation, payload, *, model):
            return self.receipt(payload, [
                {'id': 'BAD_RISK', 'status': 'fail', 'reason': 'Synthetic mismatch',
                 'confidence': .99, 'risk_level': 'critical'},
            ])

        with patch('app.business_review.c1.run_business_analysis', side_effect=sdk):
            rows = decide(state, [Question('BAD_RISK', 'bad risk'),
                                  Question('MISSING', 'missing result')], C1Client())['items']
        for row in rows.values():
            self.assertEqual(row['status'], 'needs_review')
            self.assertIsNone(row['risk_level'])
            self.assertIsNone(row['risk_reason'])
            self.assertEqual(row['related_fields'], [])
            self.assertTrue(row.get('service_error'))
        with patch('app.business_review.c1.run_business_analysis',
                   side_effect=RuntimeError('synthetic SDK outage')):
            failed = decide(state, [Question('OUTAGE', 'sdk unavailable')], C1Client())['items']['OUTAGE']
        self.assertEqual(failed['status'], 'needs_review')
        self.assertIsNone(failed['risk_level'])
        self.assertIsNone(failed['risk_reason'])
        self.assertEqual(failed['related_fields'], [])
        self.assertTrue(failed.get('service_error'))

    def test_reuse_preserves_risk_but_input_change_replaces_it_with_unknown(self):
        # Reload DB-normalized decimal input before measuring an unchanged basis.
        self.db.commit()
        self.db.refresh(self.task)
        result = self.rule('RISK_REUSE')
        ref = {'doc_code': 'DD-1', 'field_key': 'amount', 'page': 1, 'text': 'Amount 100'}

        def first(operation, payload, *, model):
            return self.receipt(payload, [{'id': 'RISK_REUSE', 'status': 'pass',
                'reason': 'Synthetic check', 'evidence_refs': [ref],
                'risk_level': 'high', 'risk_reason': '该发现影响重大',
                'related_fields': [{'doc_id': self.doc.id, 'field_key': 'amount'}]}])

        with (patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True),
              patch('app.business_review.c1.run_business_analysis', side_effect=first)):
            first_run = create_review_run(self.db, self.task, results=[result])
        self.db.commit()
        original_id = first_run.id
        with (patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True),
              patch('app.business_review.c1.run_business_analysis',
                    side_effect=AssertionError('unchanged basis must reuse')) as sdk):
            reused, decision = evaluate_review(self.task, [result], previous_run=first_run)
        sdk.assert_not_called()
        self.assertIn('RISK_REUSE', decision['reused_rule_ids'])
        self.assertEqual(reused[0]['risk_level'], 'high')
        self.assertEqual(reused[0]['related_fields'],
                         [{'doc_id': self.doc.id, 'field_key': 'amount'}])

        self.doc.fields = {**self.doc.fields, 'amount': '200'}
        self.db.commit()
        self.assertFalse(run_response(first_run, self.task)['is_current'])

        def changed(operation, payload, *, model):
            return self.receipt(payload, [{'id': 'RISK_REUSE', 'status': 'needs_review',
                'reason': 'Changed input needs review', 'confidence': .1}])

        with (patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True),
              patch('app.business_review.c1.run_business_analysis', side_effect=changed) as sdk):
            evaluation = evaluate_review(self.task, [result], previous_run=first_run)
        sdk.assert_called_once()
        self.assertEqual(evaluation[1]['reused_rule_ids'], [])
        current = create_review_run(self.db, self.task, results=[result], evaluation=evaluation)
        self.db.commit()
        shown = run_response(review_for_display(self.db, self.task.id), self.task)
        self.assertEqual(shown['run_id'], current.id)
        self.assertTrue(shown['is_current'])
        self.assertIsNone(shown['findings'][0]['risk_level'])
        self.assertEqual(shown['findings'][0]['related_fields'], [])
        self.assertEqual(self.db.get(models.BusinessReviewRun, original_id).findings[0]['risk_level'], 'high')

    def test_legacy_run_and_mid_review_stale_result_do_not_gain_risk(self):
        legacy = models.BusinessReviewRun(task_id=self.task.id, input_hash=input_fingerprint(self.task),
            status='needs_review', decision_model={'status': 'partial', 'version': VERSION},
            findings=[{'finding_id': 'LEGACY', 'rule_id': 'LEGACY', 'status': 'fail',
                       'confidence': .99, 'requires_resolution': True}])
        self.db.add(legacy)
        self.db.commit()
        old = run_response(review_for_display(self.db, self.task.id), self.task)['findings'][0]
        self.assertNotIn('risk_level', old)
        self.assertNotIn('related_fields', old)

        def changed_during_sdk(operation, payload, *, model):
            self.doc.fields = {**self.doc.fields, 'amount': '200'}
            return self.receipt(payload, [{'id': 'STALE', 'status': 'needs_review',
                'reason': 'Old input', 'risk_level': 'high', 'risk_reason': 'Old analysis',
                'related_fields': [{'doc_id': self.doc.id, 'field_key': 'amount'}]}])

        finding = self.finding('STALE')
        with patch('app.business_review.c1.run_business_analysis', side_effect=changed_during_sdk):
            review_rules(self.task, [finding], C1Client())
        self.assertEqual(finding['route'], 'stale_input')
        self.assertIsNone(finding['risk_level'])
        self.assertEqual(finding['related_fields'], [])
        self.assertFalse(run_response(legacy, self.task)['is_current'])
        self.assertNotIn('risk_level', self.db.get(models.BusinessReviewRun, legacy.id).findings[0])


if __name__ == '__main__':
    unittest.main()
