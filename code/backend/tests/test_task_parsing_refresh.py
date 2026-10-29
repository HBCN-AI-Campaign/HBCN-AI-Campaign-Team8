"""Existing-task recovery through the real API; isolated SQLite, no network."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from app import models
from app.config import settings
from app.parsing.rule_fields import project_rule_fields
from app.business_review.parsing_refresh import apply_document
from . import test_field_verifications as fixtures


RUN = 'a' * 32
SOURCE = {'page': 1, 'bbox': [.1, .1, .3, .3], 'confidence': .99}


def offline_c1(*args, **kwargs):
    return {'status': 'completed', 'runs': [], 'calls': [], 'skipped': []}


def offline_field_decisions(values=None):
    values = values or {}

    def answer(operation, payload):
        assert operation == 'field_resolution'
        return {'items': [dict(id=item['id'], value=values.get(item['id']), value_origin='ai',
            verification_status='needs_review' if item['id'] in values else 'missing',
            confidence=.5 if item['id'] in values else None, reason='isolated fixture result',
            reminder=[], evidence_refs=[{'doc_code': item['id'].split(':', 1)[0],
                'page': 1, 'text': str(values[item['id']])}] if item['id'] in values else [])
            for item in payload['items']], 'model_trace': [{'model': 'isolated-fixture'}], 'error': None}

    return answer


class TaskParsingRefreshTests(unittest.TestCase):
    def setUp(self):
        fixtures.FieldVerificationTests.setUp(self)
        rule_patch = patch('app.business_review.c1_workflow.run_c1', side_effect=offline_c1)
        model_patch = patch('app.assistant_business.run_business_analysis',
                            side_effect=AssertionError('undeclared external model call in isolated test'))
        rule_patch.start(); model_patch.start()
        self.addCleanup(model_patch.stop)
        self.addCleanup(rule_patch.stop)

    tearDown = fixtures.FieldVerificationTests.tearDown
    make_task = fixtures.FieldVerificationTests.make_task

    def test_partial_ai_failure_preserves_existing_value_source_and_marks_needs_review(self):
        doc = type('Doc', (), {})()
        doc.doc_code = 'CC-01'; doc.type_code = 'COMMERCIAL_CONTRACT'; doc.pdf_file = 'uploads/cc.pdf'
        source = {'page': 2, 'bbox': [.1, .1, .3, .3]}
        doc.field_sources = {'buyer': source, 'seller': source}; doc.field_verifications = []
        doc.fields = {'buyer': 'Buyer A', 'seller': 'Seller A', '_parsing': {
            'source_sha256': 'digest', 'fields': {
                'buyer': {'status': 'accepted', 'final_value': 'Buyer A', 'machine': {'value': 'Buyer A'}},
                'seller': {'status': 'accepted', 'final_value': 'Seller A', 'machine': {'value': 'Seller A'}},
            }}}
        refreshed = {'source_sha256': 'digest', 'pdf_file': 'uploads/cc.pdf', 'type_code': 'COMMERCIAL_CONTRACT',
            'field_resolution': {'errors': [{'id': 'CC-01:buyer', 'code': 'SDK_FIELD_RESOLUTION_ITEM_ERROR'},
                                            {'id': 'CC-01:seller', 'code': 'AI_FIELD_MISSING_OR_DUPLICATE_ID'}]},
            'fields': [
                {'key': 'buyer', 'value': None, 'effective_value': None, 'status': 'needs_review',
                 'verification_status': 'needs_review'},
                {'key': 'seller', 'value': None, 'effective_value': None, 'status': 'needs_review',
                 'verification_status': 'needs_review'},
            ]}
        self.assertTrue(apply_document(doc, refreshed, actor_id=3))
        self.assertEqual(doc.fields['buyer'], 'Buyer A'); self.assertEqual(doc.fields['seller'], 'Seller A')
        self.assertEqual(doc.field_sources['buyer'], source); self.assertEqual(doc.field_sources['seller'], source)
        self.assertEqual(doc.fields['_parsing_current']['fields']['buyer']['status'], 'needs_review')
        self.assertEqual(doc.fields['_parsing_current']['fields']['buyer']['machine']['verification_status'], 'needs_review')

    def test_partial_ai_success_applies_only_successful_item(self):
        doc = type('Doc', (), {})()
        doc.doc_code = 'CC-01'; doc.type_code = 'COMMERCIAL_CONTRACT'; doc.pdf_file = 'uploads/cc.pdf'
        doc.field_sources = {'buyer': {'page': 1}, 'seller': {'page': 2}}; doc.field_verifications = []
        doc.fields = {'buyer': 'Old Buyer', 'seller': 'Old Seller', '_parsing': {
            'source_sha256': 'digest', 'fields': {
                'buyer': {'status': 'accepted', 'final_value': 'Old Buyer', 'machine': {'value': 'Old Buyer'}},
                'seller': {'status': 'accepted', 'final_value': 'Old Seller', 'machine': {'value': 'Old Seller'}},
            }}}
        refreshed = {'source_sha256': 'digest', 'pdf_file': 'uploads/cc.pdf', 'type_code': 'COMMERCIAL_CONTRACT',
            'field_resolution': {'errors': [{'id': 'CC-01:seller', 'code': 'SDK_FIELD_RESOLUTION_ITEM_ERROR'}]},
            'fields': [
                {'key': 'buyer', 'value': 'New Buyer', 'effective_value': 'New Buyer', 'status': 'accepted',
                 'verification_status': 'needs_review', 'value_origin': 'ai', 'ai_resolution_applied': True,
                 'source': {'page': 3}},
                {'key': 'seller', 'value': None, 'effective_value': None, 'status': 'needs_review',
                 'verification_status': 'needs_review'},
            ]}
        apply_document(doc, refreshed, actor_id=3)
        self.assertEqual(doc.fields['buyer'], 'New Buyer'); self.assertEqual(doc.fields['seller'], 'Old Seller')
        self.assertEqual(doc.field_sources['buyer'], {'page': 3}); self.assertEqual(doc.field_sources['seller'], {'page': 2})

    def test_run_errors_preserve_work_value_through_decisions_and_rules(self):
        for kind in ('item', 'missing', 'duplicate', 'unavailable'):
            with self.subTest(kind=kind):
                code, doc_id, raw, dto = self.prepare()
                with self.sessions() as db:
                    doc = db.get(models.Document, doc_id)
                    fields = deepcopy(doc.fields)
                    fields['amount'] = '75'
                    fields['_parsing']['fields']['amount'].update(final_value='75', status='accepted',
                        machine={'value': '75', 'effective_value': '75', 'value_origin': 'ai'})
                    doc.fields = fields
                    db.commit()
                dto['documents'][0]['fields'][0].update(value='999', effective_value='999',
                    status='needs_review', verification_status='needs_review', method='ocr_semantic')
                item = {'id': 'DD-1:amount', 'error': 'failed', 'value': None,
                        'value_origin': 'ai', 'verification_status': 'needs_review'}
                items = [item] if kind == 'item' else [item, item] if kind == 'duplicate' else []
                kwargs = {'side_effect': RuntimeError('offline unavailable')} if kind == 'unavailable' else {
                    'return_value': {'items': items, 'model_trace': [], 'error': 'partial'}}
                with patch('app.business_review.parsing_refresh.recover_run', return_value=dto), patch(
                        'app.assistant_business.run_business_analysis', **kwargs):
                    response = self.client.post(f'/api/tasks/{code}/refresh-parsing?resolve_with_ai=true',
                                                headers=self.reviewer)
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                saved = result['task']['documents'][0]
                self.assertEqual(saved['fields']['amount'], '75')
                self.assertEqual(saved['field_sources']['amount'], SOURCE)
                self.assertEqual(saved['field_decisions']['amount']['effective_value'], '75')
                self.assertEqual(saved['field_decisions']['amount']['verification_status'], 'needs_review')
                self.assertEqual(saved['fields']['_rule_fields']['amount']['value'], '75')
                audit = saved['fields']['_parsing_current']['field_resolution']
                self.assertEqual(audit['status'], 'partial_error')
                self.assertEqual(audit['preserved_fields'][0]['key'], 'amount')
                self.assertEqual(result['field_resolution']['status'], 'partial_error')
                self.assertIn('DD-1:amount', result['field_resolution']['attempted_ids'])
                self.assertTrue(all(identity.startswith('DD-1:')
                                    for identity in result['field_resolution']['attempted_ids']))
                self.assertEqual(result['field_resolution']['applied_ids'], [])

    def test_offline_empty_redecision_keeps_existing_work_value_and_source(self):
        code, doc_id, raw, dto = self.prepare()
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            fields = deepcopy(doc.fields)
            fields['amount'] = '75'
            fields['_parsing']['fields']['amount'].update(final_value='75', status='accepted')
            doc.fields = fields
            db.commit()
        dto['documents'][0]['fields'][0].update(value=None, effective_value=None,
            status='rejected', verification_status='needs_review', source=None)
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto):
            response = self.client.post(f'/api/tasks/{code}/refresh-parsing', headers=self.reviewer)
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()['task']['documents'][0]
        self.assertEqual(saved['fields']['amount'], '75')
        self.assertEqual(saved['field_sources']['amount'], SOURCE)
        self.assertEqual(saved['field_decisions']['amount']['effective_value'], '75')
        self.assertEqual(saved['field_decisions']['amount']['verification_status'], 'needs_review')

    def test_single_document_scope_limits_sdk_application_and_audit(self):
        code, doc_id, raw, dto = self.prepare()
        others = {}
        with self.sessions() as db:
            target = db.get(models.Document, doc_id)
            for index in range(6):
                other = models.Document(task_id=target.task_id, doc_code=f'OTHER-{index}',
                    type_code=target.type_code, fields=deepcopy(target.fields),
                    field_sources=deepcopy(target.field_sources), pdf_file=target.pdf_file)
                db.add(other)
                db.flush()
                others[other.id] = (deepcopy(other.fields), deepcopy(other.field_sources))
                receipt = deepcopy(dto['documents'][0])
                receipt.update(doc_code=other.doc_code, source_sha256='wrong-unselected-binding')
                dto['documents'].append(receipt)
            db.commit()
        dto['documents'][0]['fields'][0].update(status='needs_review', verification_status='needs_review',
                                              method='ocr_semantic')
        decision = dict(id='DD-1:amount', value='123.45', value_origin='ai',
            verification_status='needs_review', confidence=.2, reason='offline selection',
            reminder=[], evidence_refs=[{'doc_code': 'DD-1', 'page': 1, 'text': '123.45'}])
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto) as recover, patch(
                'app.assistant_business.run_business_analysis', return_value={
                    'items': [decision], 'model_trace': [], 'error': None}) as sdk:
            response = self.client.post(
                f'/api/tasks/{code}/refresh-parsing?resolve_with_ai=true&document_id={doc_id}',
                headers=self.reviewer)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        recover.assert_called_once()
        sdk.assert_called_once()
        self.assertEqual([d['doc_code'] for d in sdk.call_args.args[1]['documents']], ['DD-1'])
        self.assertEqual(result['changed_documents'], ['DD-1'])
        self.assertEqual(result['scope'], {'mode': 'document', 'document_ids': [doc_id], 'doc_codes': ['DD-1']})
        self.assertIn('DD-1:amount', result['field_resolution']['attempted_ids'])
        self.assertTrue(all(identity.startswith('DD-1:')
                            for identity in result['field_resolution']['attempted_ids']))
        self.assertEqual(result['field_resolution']['applied_ids'], ['DD-1:amount'])
        with self.sessions() as db:
            self.assertEqual(db.get(models.Document, doc_id).fields['amount'], '123.45')
            for identity, snapshot in others.items():
                other = db.get(models.Document, identity)
                self.assertEqual((other.fields, other.field_sources), snapshot)
            task_id = db.get(models.Document, doc_id).task_id
            for action in ('refresh_parsing', 'resolve_fields_ai'):
                event = db.query(models.BusinessReviewEvent).filter_by(task_id=task_id, action=action).one()
                self.assertEqual(event.detail['scope'], result['scope'])

    def test_single_document_scope_rejects_foreign_document_before_recovery(self):
        code, doc_id, raw, dto = self.prepare()
        foreign_code, foreign_id = self.make_task()
        with patch('app.business_review.parsing_refresh.recover_run') as recover, patch(
                'app.assistant_business.run_business_analysis') as sdk:
            response = self.client.post(
                f'/api/tasks/{code}/refresh-parsing?resolve_with_ai=true&document_id={foreign_id}',
                headers=self.reviewer)
        self.assertEqual(response.status_code, 404, response.text)
        recover.assert_not_called()
        sdk.assert_not_called()
        with self.sessions() as db:
            self.assertNotIn('_parsing_current', db.get(models.Document, doc_id).fields)

    def prepare(self):
        code, doc_id = self.make_task()
        raw = {'run_id': RUN, 'source_sha256': 'same-source', 'schema_version': 'fixture-v1',
               'fields': {'amount': {'status': 'needs_review', 'final_value': None, 'machine': {
                   'key': 'amount', 'value': None, 'suggested_value': '100', 'source': SOURCE}}},
               'unresolved_fields': ['amount'], 'unresolved_required': ['amount'], 'document_errors': []}
        fields = {'amount': None, '_parsing': deepcopy(raw)}
        fields['_rule_fields'] = project_rule_fields('DRAWDOWN_INSTRUCTION', fields)
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            doc.fields = fields
            doc.field_sources = {'amount': deepcopy(SOURCE)}
            doc.pdf_file = 'uploads/fixture.pdf'
            db.commit()
        dto = {'documents': [{'doc_code': 'DD-1', 'type_code': 'DRAWDOWN_INSTRUCTION',
                'source_sha256': 'same-source', 'schema_version': 'fixture-v1', 'pdf_file': 'uploads/fixture.pdf',
                'issues': [], 'field_diagnostics': {'amount': {'status': 'accepted'}},
                'fields': [{'key': 'amount', 'value': '100', 'effective_value': '100',
                            'suggested_value': '100', 'status': 'accepted', 'verification_status': 'accepted',
                            'source': deepcopy(SOURCE), 'required': True, 'issues': []}]}],
               'decision_refresh': {'adopted': [{'doc_code': 'DD-1', 'key': 'amount'}]}}
        return code, doc_id, raw, dto

    def test_api_applies_current_fact_and_diagnostics_and_repeat_is_noop_without_models(self):
        code, doc_id, raw, dto = self.prepare()
        with self.sessions() as db:
            task_id = db.get(models.Document, doc_id).task_id
            before_count = db.query(models.BusinessReviewRun).filter_by(task_id=task_id).count()
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto) as recover, \
                patch('app.assistant_business.run_business_analysis',
                      side_effect=offline_field_decisions({'DD-1:amount': '100'})) as sdk, \
                patch('app.business_review.c1_workflow.run_c1', side_effect=offline_c1) as model:
            url = f'/api/tasks/{code}/refresh-parsing'
            response = self.client.post(url, headers=self.reviewer)
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()
            self.assertEqual(data['status'], 'changed')
            self.assertEqual(data['decision_model']['status'], 'completed')
            doc = data['task']['documents'][0]
            self.assertEqual(doc['fields']['amount'], '100')
            self.assertEqual(doc['field_decisions']['amount']['effective_value'], '100')
            self.assertEqual(doc['fields']['_rule_fields']['amount']['value'], '100')
            self.assertEqual(doc['fields']['_parsing'], raw)
            self.assertEqual(doc['fields']['_parsing_current']['field_diagnostics']['amount']['status'], 'accepted')
            first_source = doc['field_sources']['amount']
            repeated = self.client.post(url, headers=self.reviewer)
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()['status'], 'noop')
            self.assertEqual(repeated.json()['review_run_id'], data['review_run_id'])
            self.assertEqual(repeated.json()['task']['documents'][0]['fields']['amount'], '100')
            self.assertEqual(repeated.json()['task']['documents'][0]['field_sources']['amount'], first_source)
            model.assert_called_once()
            sdk.assert_called_once()
            self.assertEqual(recover.call_count, 2)
        with self.sessions() as db:
            saved = db.get(models.Document, doc_id)
            self.assertEqual(saved.fields['_parsing'], raw)
            task = db.get(models.ReviewTask, saved.task_id)
            self.assertEqual(db.query(models.BusinessReviewRun).filter_by(task_id=task.id).count(), before_count + 1)
            first_run = db.get(models.BusinessReviewRun, data['review_run_id'])
            self.assertIn('DD-1:amount', first_run.decision_model['field_resolution']['attempted_ids'])
            ai_events = db.query(models.BusinessReviewEvent).filter_by(
                task_id=task.id, run_id=first_run.id, action='resolve_fields_ai').all()
            self.assertTrue(any('DD-1:amount' in event.detail['attempted_ids'] for event in ai_events))
            from app.rule_engine.runner import build_bundle, _field_state
            self.assertEqual(build_bundle([saved]).first('DRAWDOWN_INSTRUCTION')['amount'], '100')
            pending, unresolved = _field_state(saved.fields, {})
            self.assertIn('amount', pending)
            self.assertIn('amount', unresolved)
        report = self.client.get(f'/api/tasks/{code}/business-review/process-report', headers=self.operator)
        self.assertEqual(report.status_code, 200, report.text)

    def test_opt_in_sdk_resolution_returns_diagnostics_and_keeps_item_error_unresolved(self):
        code, doc_id, raw, dto = self.prepare()
        field = dto['documents'][0]['fields'][0]
        field.update(value=None, effective_value=None, status='needs_review',
                     verification_status='needs_review', method='ocr_semantic', value_origin='unknown',
                     issues=['LOW_OCR_SCORE'])
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto), \
             patch('app.assistant_business.run_business_analysis', return_value={
                 'items': [{'id': 'DD-1:amount', 'error': 'adapter item failed', 'value_origin': 'ai',
                            'value': None, 'verification_status': 'needs_review'}],
                 'model_trace': [{'model': 'offline-fixture'}], 'error': None}) as sdk:
            response = self.client.post(f'/api/tasks/{code}/refresh-parsing?resolve_with_ai=true',
                                        headers=self.reviewer)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result['field_resolution']['model_trace'], [{'model': 'offline-fixture'}])
        self.assertIn('SDK_FIELD_RESOLUTION_ITEM_ERROR', [error['code'] for error in result['field_resolution']['errors']])
        self.assertEqual(sdk.call_args.args[0], 'field_resolution')
        self.assertEqual(sdk.call_args.args[1]['task_id'], result['task_id'])
        machine = result['task']['documents'][0]['fields']['_parsing_current']['fields']['amount']['machine']
        self.assertEqual(machine['verification_status'], 'needs_review')
        self.assertIsNone(result['task']['documents'][0]['fields']['amount'])
        with self.sessions() as db:
            task = db.query(models.ReviewTask).filter_by(task_code=code).one()
            event = db.query(models.BusinessReviewEvent).filter_by(task_id=task.id,
                action='resolve_fields_ai').one()
            self.assertEqual(event.actor_id, db.query(models.User).filter_by(username='fv-reviewer').one().id)
            self.assertEqual(event.detail['errors'], result['field_resolution']['errors'])

    def test_automatic_refresh_applies_sdk_value_without_reapplying_cached_item(self):
        code, doc_id, raw, dto = self.prepare()
        field = dto['documents'][0]['fields'][0]
        field.update(status='needs_review', verification_status='needs_review', method='ocr_semantic')
        decision = dict(id='DD-1:amount', value='123.45', value_origin='ai',
            verification_status='needs_review', confidence=.1, reason='offline source interpretation',
            reminder=['verify original'], evidence_refs=[{'doc_code':'DD-1','page':1,'text':'123.45'}])
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto), \
             patch('app.assistant_business.run_business_analysis', return_value={
                 'items':[decision], 'model_trace':[{'model':'offline-fixture'}], 'error':None}) as sdk:
            plain = self.client.post(f'/api/tasks/{code}/refresh-parsing', headers=self.reviewer)
            self.assertEqual(plain.status_code, 200, plain.text)
            sdk.assert_called_once()
            response = self.client.post(f'/api/tasks/{code}/refresh-parsing?resolve_with_ai=true', headers=self.reviewer)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(sdk.called)
        data = response.json()
        saved = data['task']['documents'][0]
        self.assertEqual(saved['fields']['amount'], '123.45')
        self.assertEqual(saved['fields']['_parsing'], raw)
        self.assertEqual(saved['fields']['_parsing_current']['fields']['amount']['machine']['value_origin'], 'ai')
        self.assertEqual(saved['field_decisions']['amount']['verification_status'], 'needs_review')
        self.assertIn('DD-1:amount', plain.json()['field_resolution']['applied_ids'])
        self.assertIn('DD-1:amount', plain.json()['field_resolution']['attempted_ids'])
        self.assertIsNotNone(sdk.call_args.args[1]['task_version'])
        # An old cached AI marker is neither a current attempt nor an application.
        field.update(value='999', effective_value='999', value_origin='ai',
                     ai_resolution_applied=True, method='sdk_field_resolution', status='accepted')
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto), patch(
                'app.assistant_business.run_business_analysis', side_effect=offline_field_decisions()) as cached_sdk:
            cached = self.client.post(f'/api/tasks/{code}/refresh-parsing?resolve_with_ai=true',
                                      headers=self.reviewer)
        self.assertEqual(cached.status_code, 200, cached.text)
        self.assertFalse(any(item['id'] == 'DD-1:amount' for call in cached_sdk.call_args_list
                             for item in call.args[1]['items']))
        self.assertNotIn('DD-1:amount', cached.json()['field_resolution']['applied_ids'])
        self.assertEqual(cached.json()['task']['documents'][0]['field_decisions']['amount']['effective_value'], '123.45')

    def test_manual_edit_confirmation_and_absent_override_machine_and_remain_current(self):
        code, doc_id, raw, dto = self.prepare()
        recovery = patch('app.business_review.parsing_refresh.recover_run', return_value=dto)
        sdk = patch('app.assistant_business.run_business_analysis',
                    side_effect=offline_field_decisions({'DD-1:amount': '100'}))
        recovery.start(); sdk.start()
        self.addCleanup(sdk.stop); self.addCleanup(recovery.stop)
        with patch.object(settings, 'BUSINESS_REVIEW_C1_ENABLED', False):
            edit = self.client.patch(f'/api/tasks/{code}/documents/{doc_id}/fields', headers=self.operator,
                json={'updates': [{'field_key': 'amount', 'value': '75', 'source': SOURCE, 'source_sha256': 'same-source'}]})
            self.assertEqual(edit.status_code, 200, edit.text)
            confirm = self.client.post(f'/api/tasks/{code}/documents/{doc_id}/field-verifications',
                headers=self.reviewer, json=[{'field_key': 'amount', 'status': 'confirmed'}])
            self.assertEqual(confirm.status_code, 200, confirm.text)
        before = confirm.json()['documents'][0]
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto):
            response = self.client.post(f'/api/tasks/{code}/refresh-parsing', headers=self.reviewer)
        self.assertEqual(response.status_code, 200, response.text)
        doc = response.json()['task']['documents'][0]
        self.assertEqual(doc['fields']['amount'], '75')
        self.assertEqual(doc['verification_statuses']['amount'], 'confirmed')
        self.assertEqual(doc['field_decisions']['amount']['effective_value'], '75')
        self.assertEqual(doc['fields']['_field_edits'], before['fields']['_field_edits'])
        self.assertEqual(doc['fields']['_parsing'], raw)
        with self.sessions() as db:
            from app.business_review.c1_workflow import semantic_inputs
            from app.business_review.service import _has_complete_source_location

            confirmed = db.get(models.Document, doc_id)
            task = db.get(models.ReviewTask, confirmed.task_id)
            evidence, gaps = semantic_inputs(task, {'DRAWDOWN_INSTRUCTION': 'amount'},
                                            _has_complete_source_location, [],
                                            {0: {'amount': 'confirmed'}})
            self.assertEqual(evidence[0]['value'], '75')
            self.assertEqual(evidence[0]['verification_status'], 'verified')
            self.assertFalse(any(gap['field_key'] == 'amount' for gap in gaps))
        # Explicit absence must also keep priority over a later machine value.
        with patch.object(settings, 'BUSINESS_REVIEW_C1_ENABLED', False):
            self.client.patch(f'/api/tasks/{code}/documents/{doc_id}/fields', headers=self.operator,
                              json={'updates': [{'field_key': 'amount', 'value': None}]})
            absent = self.client.post(f'/api/tasks/{code}/documents/{doc_id}/field-verifications',
                headers=self.reviewer, json=[{'field_key': 'amount', 'status': 'absent_in_source', 'source_ref': '原件无此项'}])
            self.assertEqual(absent.status_code, 200, absent.text)
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto):
            again = self.client.post(f'/api/tasks/{code}/refresh-parsing', headers=self.reviewer)
        doc = again.json()['task']['documents'][0]
        self.assertIsNone(doc['fields']['amount'])
        self.assertEqual(doc['verification_statuses']['amount'], 'absent_in_source')
        self.assertIsNone(doc['field_decisions']['amount']['effective_value'])

    def test_identity_mismatch_rolls_back_without_partial_application(self):
        code, doc_id, raw, dto = self.prepare()
        dto['documents'][0]['source_sha256'] = 'different-source'
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto), patch(
                'app.assistant_business.run_business_analysis') as sdk:
            response = self.client.post(f'/api/tasks/{code}/refresh-parsing', headers=self.reviewer)
            sdk.assert_not_called()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['field_resolution']['status'], 'partial_error')
        self.assertIn('SOURCE_BINDING_MISMATCH',
                      [error['code'] for error in response.json()['field_resolution']['errors']])
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            self.assertIsNone(doc.fields['amount'])
            self.assertNotIn('_parsing_current', doc.fields)

    def test_import_time_human_confirmation_keeps_its_value_and_source(self):
        code, doc_id, raw, dto = self.prepare()
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            fields = deepcopy(doc.fields)
            fields['amount'] = '75'
            fields['_parsing']['fields']['amount'].update(status='confirmed', final_value='75',
                confirmed_by=1, source=deepcopy(SOURCE), confirmation_reason='建单时选定原件候选')
            doc.fields = fields
            db.commit()
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto):
            response = self.client.post(f'/api/tasks/{code}/refresh-parsing', headers=self.reviewer)
        self.assertEqual(response.status_code, 200, response.text)
        decision = response.json()['task']['documents'][0]['field_decisions']['amount']
        self.assertEqual((decision['effective_value'], decision['verification_status']), ('75', 'confirmed'))

    def test_suggestion_fallback_reads_current_adjudication_instead_of_original_machine(self):
        code, doc_id, raw, dto = self.prepare()
        current_source = {'page': 2, 'bbox': [.2, .2, .4, .4], 'confidence': .8}
        machine = dto['documents'][0]['fields'][0]
        machine.update(value=None, effective_value=None, suggested_value='200',
                       status='needs_review', verification_status='needs_review',
                       method='ocr_semantic', source=deepcopy(current_source),
                       candidates=[{'normalized_value': '200', 'source': deepcopy(current_source),
                                    'issues': ['VISUAL_AMBIGUOUS']}], issues=['VISUAL_AMBIGUOUS'])
        with patch('app.business_review.parsing_refresh.recover_run', return_value=dto), patch(
                'app.assistant_business.run_business_analysis', side_effect=offline_field_decisions()):
            response = self.client.post(f'/api/tasks/{code}/refresh-parsing', headers=self.reviewer)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        doc = result['task']['documents'][0]
        self.assertEqual(doc['field_decisions']['amount']['suggested_value'], '200')
        self.assertEqual(doc['fields']['amount'], '200')
        self.assertEqual(doc['field_decisions']['amount']['effective_value'], '200')
        self.assertEqual(doc['field_decisions']['amount']['verification_status'], 'needs_review')
        self.assertNotEqual(doc['field_decisions']['amount']['value_origin'], 'ai')
        self.assertEqual(doc['field_sources']['amount'], current_source)
        self.assertEqual(doc['field_decisions']['amount']['source'], current_source)
        self.assertEqual(doc['fields']['_parsing_current']['fields']['amount']['machine']['method'], 'ocr_semantic')
        self.assertIn('DD-1:amount', result['field_resolution']['attempted_ids'])
        self.assertNotIn('DD-1:amount', result['field_resolution']['applied_ids'])
        self.assertEqual(doc['fields']['_parsing']['fields']['amount']['machine']['suggested_value'], '100')
        self.assertEqual(doc['fields']['_parsing']['fields']['amount']['machine']['source'], SOURCE)
        with self.sessions() as db:
            from app.business_review.c1_workflow import semantic_inputs
            from app.business_review.service import _has_complete_source_location
            saved = db.get(models.Document, doc_id)
            task = db.get(models.ReviewTask, saved.task_id)
            evidence, gaps = semantic_inputs(task, {'DRAWDOWN_INSTRUCTION': 'amount'},
                                            _has_complete_source_location, [], {})
            self.assertEqual(evidence[0]['value'], '200')
            self.assertEqual(evidence[0]['verification_status'], 'unverified')

    def test_patch_then_verify_commit_current_input_without_implicit_ai_and_explicit_run_consumes_it(self):
        code, doc_id, raw, dto = self.prepare()
        recovery = patch('app.business_review.parsing_refresh.recover_run', return_value=dto)
        sdk = patch('app.assistant_business.run_business_analysis',
                    side_effect=offline_field_decisions({'DD-1:amount': '100'}))
        recovery.start(); sdk.start()
        self.addCleanup(sdk.stop); self.addCleanup(recovery.stop)
        with patch.object(settings, 'BUSINESS_REVIEW_C1_ENABLED', True), \
                patch('app.business_review.c1_workflow.run_c1', return_value={
                    'status': 'no_eligible_nodes', 'runs': [], 'calls': [], 'skipped': []}) as ai:
            edit = self.client.patch(f'/api/tasks/{code}/documents/{doc_id}/fields', headers=self.operator,
                json={'updates': [{'field_key': 'amount', 'value': '75', 'source': SOURCE, 'source_sha256': 'same-source'}]})
            self.assertEqual(edit.status_code, 200, edit.text)
            snapshot = self.client.get(f'/api/tasks/{code}/business-review', headers=self.reviewer).json()
            self.assertEqual(snapshot['decision_model']['status'], 'no_eligible_nodes')
            verify = self.client.post(f'/api/tasks/{code}/documents/{doc_id}/field-verifications',
                headers=self.reviewer, json=[{'field_key': 'amount', 'status': 'confirmed'}])
            self.assertEqual(verify.status_code, 200, verify.text)
            doc = verify.json()['documents'][0]
            self.assertEqual(doc['fields']['amount'], '75')
            self.assertEqual(doc['field_sources']['amount'], SOURCE)
            self.assertEqual(doc['verification_statuses']['amount'], 'confirmed')
            self.assertEqual(doc['field_decisions']['amount']['effective_value'], '75')
            self.assertTrue(verify.json()['result_counts'])
            self.assertGreaterEqual(ai.call_count, 2)
            snapshot = self.client.get(f'/api/tasks/{code}/business-review', headers=self.reviewer).json()
            self.assertTrue(snapshot['is_current'])
            run = self.client.post(f'/api/tasks/{code}/run', headers=self.reviewer)
            self.assertEqual(run.status_code, 200, run.text)
            self.assertGreaterEqual(ai.call_count, 3)
