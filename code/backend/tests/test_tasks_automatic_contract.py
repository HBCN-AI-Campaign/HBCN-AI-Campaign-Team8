"""Synthetic ASGI contracts for the mounted tasks router; all external AI mocked."""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from app import models
from app.config import settings
from app.business_review import c1
from app.business_review.service import input_fingerprint, eager_load_verifications
from app.business_review.verifications import effective_statuses
from . import test_field_verifications as fixtures
from . import test_task_parsing_refresh as refresh_fixtures


class AutomaticTaskContracts(unittest.TestCase):
    make_task = fixtures.FieldVerificationTests.make_task
    prepare = refresh_fixtures.TaskParsingRefreshTests.prepare

    def setUp(self):
        self.sdk_inputs = []
        self.jev_requests = []
        self.values = {'amount': '125.50', 'currency': 'CNY'}
        self.fail_fields = False
        self.patches = [
            patch.object(settings, 'BUSINESS_REVIEW_C1_ENABLED', True),
            patch('app.assistant_business.run_business_analysis', side_effect=self.sdk),
        ]
        original_init = c1.C1Client.__init__
        def initialize(client, *args, **kwargs):
            args = list(args)
            args[:4] = ['https://offline.invalid', 'synthetic', '', '']
            kwargs['transport'] = httpx.MockTransport(self.jev)
            original_init(client, *args, **kwargs)
        self.patches.append(patch.object(c1.C1Client, '__init__', initialize))
        for mocked in self.patches:
            mocked.start()
            self.addCleanup(mocked.stop)
        fixtures.FieldVerificationTests.setUp(self)
        receipt_sessions = patch('app.parsing.jobs._sessions', return_value=self.sessions)
        receipt_sessions.start()
        self.addCleanup(receipt_sessions.stop)

    tearDown = fixtures.FieldVerificationTests.tearDown

    def jev(self, request):
        self.jev_requests.append(request)
        return httpx.Response(400, json={'error': 'synthetic failure for fallback coverage'})

    def sdk(self, operation, payload):
        self.sdk_inputs.append((operation, deepcopy(payload)))
        if operation == 'rule_review':
            return {'items': [dict(id=i['id'], status='needs_review', confidence=None,
                reason='Synthetic external check unresolved', reminder=['Synthetic reminder'], evidence_refs=[])
                for i in payload['items']], 'model_trace': []}
        if self.fail_fields:
            return {'items': [], 'error': 'synthetic SDK unavailable', 'model_trace': []}
        return {'items': [dict(id=i['id'], value=self.values.get(i['id'].rsplit(':', 1)[-1]),
            value_origin='ai', verification_status='verified' if self.values.get(i['id'].rsplit(':', 1)[-1]) is not None else 'missing',
            confidence=None, reason='Synthetic field decision', reminder=[], evidence_refs=[])
            for i in payload['items']], 'model_trace': []}

    def run_case(self, code):
        response = self.client.post(f'/api/tasks/{code}/business-review/run', headers=self.reviewer)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def fields_requested(self):
        return [i['id'] for op, p in self.sdk_inputs if op == 'field_resolution' for i in p['items']]

    def test_one_main_post_resolves_fields_routes_all_business_c1_and_exports_pending_report(self):
        code, identity, raw, receipt = self.prepare()
        self.sdk_inputs.clear(); self.jev_requests.clear()
        with patch('app.business_review.parsing_refresh.recover_run', return_value=receipt):
            result = self.run_case(code)
        self.assertEqual(self.sdk_inputs[0][0], 'field_resolution')
        self.assertIn('DD-1:amount', self.fields_requested())
        self.assertTrue(self.jev_requests)
        rows = result['decision_model']['runs'][0]['items']
        self.assertNotIn('PARSING_READY', rows)
        self.assertTrue(all(r['route'] == 'llm_fallback' for r in rows.values()))
        with self.sessions() as db:
            saved = db.get(models.Document, identity)
            self.assertEqual(saved.fields['amount'], '125.50')
            self.assertEqual(saved.fields['_parsing'], raw)
            review = db.get(models.BusinessReviewRun, result['run_id'])
            self.assertEqual(review.input_hash, input_fingerprint(saved.task))
            event = db.query(models.BusinessReviewEvent).filter_by(run_id=review.id, action='resolve_fields_ai').one()
            self.assertIn('DD-1:amount', event.detail['applied_ids'])
        report = self.client.get(f'/api/tasks/{code}/business-review/process-report', headers=self.operator)
        self.assertEqual(report.status_code, 200, report.text)
        self.assertIn('Synthetic external check unresolved', report.text)
        self.assertIn('Synthetic reminder', report.text)
        self.assertEqual(self.client.get(f'/api/tasks/{code}/business-review/report', headers=self.reviewer).status_code, 409)

    def test_repeat_reuses_success_and_legal_null_without_another_field_sdk(self):
        code, identity, raw, receipt = self.prepare()
        with patch('app.business_review.parsing_refresh.recover_run', return_value=receipt):
            self.run_case(code)
            self.sdk_inputs.clear()
            self.run_case(code)
        self.assertEqual(self.fields_requested(), [])
        with self.sessions() as db:
            saved = db.get(models.Document, identity)
            self.assertEqual(saved.fields['amount'], '125.50')
            self.assertIsNone(saved.fields['borrower'])
            machine = saved.fields['_parsing_current']['fields']['borrower']['machine']
            self.assertTrue(machine['ai_resolution_applied'])
            self.assertEqual(machine['value_origin'], 'ai')

    def test_code_mapping_writes_new_value_without_requesting_that_field(self):
        code, identity, raw, receipt = self.prepare()
        receipt['documents'][0]['fields'][0].update(value='210', effective_value='210',
            method='code_mapping', value_origin='code')
        self.sdk_inputs.clear()
        with patch('app.business_review.parsing_refresh.recover_run', return_value=receipt):
            self.run_case(code)
        self.assertNotIn('DD-1:amount', self.fields_requested())
        with self.sessions() as db:
            self.assertEqual(db.get(models.Document, identity).fields['amount'], '210')

    def test_patch_and_confirmation_keep_human_value_and_rerun_current_chain(self):
        code, identity, raw, receipt = self.prepare()
        with patch('app.business_review.parsing_refresh.recover_run', return_value=receipt):
            changed = self.client.patch(f'/api/tasks/{code}/documents/{identity}/fields', headers=self.operator,
                json={'updates': [{'field_key': 'amount', 'value': '333'}]})
            self.assertEqual(changed.status_code, 200, changed.text)
            self.sdk_inputs.clear()
            confirmed = self.client.post(f'/api/tasks/{code}/documents/{identity}/field-verifications',
                headers=self.reviewer, json=[{'field_key': 'amount', 'status': 'confirmed'}])
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertNotIn('DD-1:amount', self.fields_requested())
        with self.sessions() as db:
            saved = db.get(models.Document, identity)
            eager_load_verifications(db, saved.task)
            self.assertEqual(saved.fields['amount'], '333')
            self.assertEqual(effective_statuses(saved).get('amount'), 'confirmed')
            self.assertEqual(saved.fields['_parsing'], raw)
            self.assertTrue(saved.fields['_field_edits'])

    def test_partial_sdk_failure_keeps_old_value_and_still_executes_c1(self):
        code, identity, raw, receipt = self.prepare()
        with self.sessions() as db:
            saved = db.get(models.Document, identity)
            fields = deepcopy(saved.fields)
            fields['amount'] = '75'
            fields['_parsing']['fields']['amount']['final_value'] = '75'
            saved.fields = fields
            db.commit()
        self.fail_fields = True
        self.sdk_inputs.clear()
        with patch('app.business_review.parsing_refresh.recover_run', return_value=receipt):
            result = self.run_case(code)
        self.assertTrue(any(op == 'rule_review' for op, _ in self.sdk_inputs))
        self.assertEqual(result['decision_model']['field_resolution']['status'], 'partial_error')
        with self.sessions() as db:
            self.assertEqual(db.get(models.Document, identity).fields['amount'], '75')

    def test_supplement_uses_current_digest_same_task_and_records_originals(self):
        code, identity, raw, receipt = self.prepare()
        # An old confirmation must remain in audit without protecting a replacement.
        with patch('app.business_review.parsing_refresh.recover_run', return_value=receipt):
            changed = self.client.patch(f'/api/tasks/{code}/documents/{identity}/fields', headers=self.operator,
                json={'updates': [{'field_key': 'amount', 'value': '333'}]})
            self.assertEqual(changed.status_code, 200, changed.text)
            confirmed = self.client.post(f'/api/tasks/{code}/documents/{identity}/field-verifications',
                headers=self.reviewer, json=[{'field_key': 'amount', 'status': 'confirmed'}])
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
        with self.sessions() as db:
            saved = db.get(models.Document, identity)
            saved.task.status = models.TaskStatus.NEED_SUPPLEMENT
            db.commit()
            owner = saved.task.submitted_by
        current = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator).json()
        digest = current['current_input_digest']
        # Exercise real receipt/owner/SHA/file consumption on isolated synthetic bytes.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        uploads = root / 'uploads'
        uploads.mkdir()
        source = uploads / 'new-fixture.pdf'
        source.write_bytes(b'SYNTHETIC RECEIPT CONTRACT ONLY; NOT AN OCR OR VALID-PDF TEST')
        for mocked in [patch('app.config.UPLOAD_DIR', uploads),
                       patch.dict(os.environ, {'PARSER_RUNS_DIR': str(root / 'runs')})]:
            mocked.start()
            self.addCleanup(mocked.stop)
        new_receipt = deepcopy(receipt)
        new_doc = new_receipt['documents'][0]
        new_doc.update(source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(), pdf_file='uploads/new-fixture.pdf')
        new_doc['fields'][0].update(data_type='money', label='Synthetic amount')
        from app.parsing.jobs import save_completed
        completed = save_completed(new_receipt, owner)
        new_run = completed['parse_run_id']
        payload = {'note': '', 'input_digest': digest, 'documents': [{
            'doc_code': 'DD-1', 'replaces_doc_code': 'DD-1', 'type_code': 'DRAWDOWN_INSTRUCTION',
            'pdf_file': 'uploads/new-fixture.pdf', 'parse_run_id': new_run, 'fields': {'amount': '100'}}]}
        self.sdk_inputs.clear()
        response = self.client.post(f'/api/tasks/{code}/supplement', headers=self.operator, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        with self.sessions() as db:
            saved = db.get(models.Document, identity)
            self.assertEqual(response.json()['id'], saved.task_id)
            self.assertEqual(saved.pdf_file, 'uploads/new-fixture.pdf')
            self.assertEqual(saved.fields['_parsing']['run_id'], new_run)
            self.assertEqual(saved.fields['amount'], '125.50')
            eager_load_verifications(db, saved.task)
            self.assertNotIn('amount', effective_statuses(saved))
            event = db.query(models.BusinessReviewEvent).filter_by(task_id=saved.task_id, action='supplement').one()
            self.assertEqual(event.reason, '未填写理由')
            self.assertEqual(event.detail['previous_digest'], digest)
            self.assertEqual(event.detail['previous_documents'][0]['pdf_file'], 'uploads/fixture.pdf')
            self.assertEqual(event.detail['changes'][0]['previous_document']['fields']['_parsing'], raw)
            batch = db.query(models.Supplement).filter_by(task_id=saved.task_id).one()
            self.assertEqual((batch.seq, batch.status, batch.supplement_type), (1, 'supplied', 'file'))
            self.assertEqual(batch.supplied_by, owner)
            self.assertEqual(saved.supplement_id, batch.id)
            self.assertEqual(event.detail['supplement_id'], batch.id)
            self.assertEqual(event.detail['parse_run_ids'], [new_run])
            self.assertEqual(event.detail['review_run_id'], event.run_id)
        self.assertTrue(any(op == 'rule_review' for op, _ in self.sdk_inputs))
        stale = self.client.post(f'/api/tasks/{code}/supplement', headers=self.operator, json=payload)
        self.assertEqual(stale.status_code, 409)

    def test_next_round_uses_new_batch_digest_even_when_material_values_are_unchanged(self):
        code, identity, raw, receipt = self.prepare()
        with self.sessions() as db:
            task = db.get(models.Document, identity).task
            task.status = models.TaskStatus.NEED_SUPPLEMENT
            db.commit()
        first = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator).json()
        payload = {'note': 'Synthetic clarification without changing a field',
            'input_digest': first['current_supplement_digest']}
        with patch('app.business_review.parsing_refresh.recover_run', return_value=receipt):
            response = self.client.post(f'/api/tasks/{code}/supplement', headers=self.operator, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        with self.sessions() as db:
            task = db.get(models.Document, identity).task
            task.status = models.TaskStatus.NEED_SUPPLEMENT
            db.commit()
        current = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator).json()
        self.assertNotEqual(current['current_supplement_digest'], payload['input_digest'])
        self.sdk_inputs.clear()
        stale = self.client.post(f'/api/tasks/{code}/supplement', headers=self.operator, json=payload)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.sdk_inputs, [])
        with patch('app.business_review.parsing_refresh.recover_run', return_value=receipt):
            response = self.client.post(f'/api/tasks/{code}/supplement', headers=self.operator,
                json={**payload, 'input_digest': current['current_supplement_digest'],
                      'field_updates': [{'doc_code': 'DD-1', 'field_key': 'amount', 'value': '100'}]})
        self.assertEqual(response.status_code, 200, response.text)
        with self.sessions() as db:
            batches = db.query(models.Supplement).order_by(models.Supplement.seq).all()
            self.assertEqual([batch.seq for batch in batches], [1, 2])
            self.assertEqual(db.get(models.Document, identity).supplement_id, batches[1].id)

    def test_concurrent_supplement_requests_commit_only_one_batch(self):
        from concurrent.futures import ThreadPoolExecutor
        import sqlite3
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        code, identity, raw, receipt = self.prepare()
        with self.sessions() as db:
            db.get(models.Document, identity).task.status = models.TaskStatus.NEED_SUPPLEMENT
            db.commit()
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'isolated-concurrent-supplements.db'
        source = self.engine.raw_connection()
        destination = sqlite3.connect(path)
        try: source.driver_connection.backup(destination)
        finally: source.close(); destination.close()
        engine = create_engine('sqlite:///' + str(path), connect_args={'check_same_thread': False})
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine, expire_on_commit=False)
        current = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator).json()
        payload = {'note': 'Synthetic concurrent clarification', 'input_digest': current['current_supplement_digest']}
        with patch('app.business_review.parsing_refresh.recover_run', return_value=receipt), ThreadPoolExecutor(max_workers=2) as workers:
            responses = list(workers.map(lambda _: self.client.post(f'/api/tasks/{code}/supplement',
                headers=self.operator, json=payload), range(2)))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409], [r.text for r in responses])
        with self.sessions() as db:
            self.assertEqual(db.query(models.Supplement).count(), 1)
            self.assertEqual(db.query(models.BusinessReviewEvent).filter_by(action='supplement').count(), 1)

    def test_failed_review_rolls_back_batch_and_task_changes_together(self):
        code, identity, raw, receipt = self.prepare()
        with self.sessions() as db:
            document = db.get(models.Document, identity)
            document.task.status = models.TaskStatus.NEED_SUPPLEMENT
            db.commit()
            before = deepcopy(document.fields)
        current = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator).json()
        with patch('app.business_review.orchestration.run_and_persist', side_effect=RuntimeError('synthetic review failure')):
            with self.assertRaises(RuntimeError):
                self.client.post(f'/api/tasks/{code}/supplement', headers=self.operator,
                    json={'note': 'Synthetic rollback check', 'input_digest': current['current_supplement_digest'],
                          'field_updates': [{'doc_code': 'DD-1', 'field_key': 'amount', 'value': '333'}]})
        with self.sessions() as db:
            document = db.get(models.Document, identity)
            self.assertEqual(document.task.status, models.TaskStatus.NEED_SUPPLEMENT)
            self.assertEqual(document.fields, before)
            self.assertIsNone(document.supplement_id)
            self.assertEqual(db.query(models.Supplement).count(), 0)

    def test_stale_supplement_rejected_before_receipt_or_models(self):
        code, identity, raw, receipt = self.prepare()
        with self.sessions() as db:
            db.get(models.Document, identity).task.status = models.TaskStatus.NEED_SUPPLEMENT
            db.commit()
        self.sdk_inputs.clear()
        with patch('app.business_review.supplements.verified_document') as verify:
            response = self.client.post(f'/api/tasks/{code}/supplement', headers=self.operator,
                json={'note': '', 'input_digest': 'stale'})
        self.assertEqual(response.status_code, 409)
        verify.assert_not_called()
        self.assertEqual(self.sdk_inputs, [])

    def test_get_without_review_returns_current_digest_without_running_ai(self):
        code, identity, raw, receipt = self.prepare()
        with self.sessions() as db:
            saved = db.get(models.Document, identity)
            db.query(models.BusinessReviewRun).filter_by(task_id=saved.task_id).delete()
            db.commit()
            expected = input_fingerprint(saved.task)
        self.sdk_inputs.clear(); self.jev_requests.clear()
        response = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['status'], 'not_run')
        self.assertEqual(response.json()['current_input_digest'], expected)
        self.assertEqual(self.sdk_inputs, [])
        self.assertEqual(self.jev_requests, [])
