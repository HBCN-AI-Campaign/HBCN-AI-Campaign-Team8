"""Real isolated routes: save current materials, retain history, never pay for review implicitly."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import models
from app.business_review.service import input_fingerprint
from app.business_review.supplements import supplement_input_digest
from app.routers import tasks, files
from tests import test_workbench_mail as fixtures


class MaterialMaintenanceTests(unittest.TestCase):
    new_run = fixtures.WorkbenchMailTests.new_run
    tearDown = fixtures.WorkbenchMailTests.tearDown

    def setUp(self):
        fixtures.WorkbenchMailTests.setUp(self)
        self.client.app.include_router(tasks.router)
        self.client.app.include_router(files.router)
        self.task.status = models.TaskStatus.PENDING
        self.task.association_confirmation_required = False
        self.originals = tempfile.TemporaryDirectory()
        self.addCleanup(self.originals.cleanup)
        self.uploads = Path(self.originals.name)
        self.addCleanup(patch.stopall)
        patch('app.config.UPLOAD_DIR', self.uploads).start()
        patch('app.routers.files.UPLOAD_DIR', self.uploads).start()
        self.document = self.add_document('DRAWDOWN-1', 'DRAWDOWN_INSTRUCTION', b'original-one')
        self.run.input_hash = input_fingerprint(self.task)
        self.db.commit()

    def add_document(self, code, kind, content):
        batch = hashlib.sha256(code.encode()).hexdigest()[:32]
        folder = self.uploads / batch
        folder.mkdir(exist_ok=True)
        (folder / 'original.pdf').write_bytes(content)
        (folder / '.owner.json').write_text(json.dumps({'owner_id': self.maker.id}))
        document = models.Document(task=self.task, doc_code=code, type_code=models.DocumentType(kind),
            pdf_file=f'uploads/{batch}/original.pdf', fields={'purpose': '旧用途',
                '_parsing': {'source_sha256': hashlib.sha256(content).hexdigest()}},
            field_sources={'purpose': {'page': 1}})
        self.db.add(document)
        self.db.flush()
        return document

    def test_field_save_and_confirmation_keep_old_run_without_starting_review(self):
        before = self.run.input_hash
        with patch('app.business_review.orchestration.run_and_persist') as run:
            saved = self.client.patch(f'/api/tasks/{self.task.task_code}/documents/{self.document.id}/fields',
                json={'updates': [{'field_key': 'purpose', 'value': '新用途'}]})
            self.assertEqual(saved.status_code, 200, saved.text)
            confirmed = self.client.post(f'/api/tasks/{self.task.task_code}/documents/{self.document.id}/field-verifications',
                json=[{'field_key': 'purpose', 'status': 'confirmed', 'basis_note': '已核原件', 'source_ref': ''}])
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
        run.assert_not_called()
        self.assertEqual(self.run.input_hash, before)
        self.assertEqual(self.db.query(models.BusinessReviewRun).count(), 1)
        self.assertTrue(self.task.needs_recheck)
        self.assertEqual(self.document.fields['purpose'], '新用途')
        self.assertEqual(self.task.association_data['pending_review_changes']['doc_codes'], ['DRAWDOWN-1'])

    def test_delete_removes_current_input_links_but_retains_original_and_verified_history(self):
        payment = self.add_document('PAYMENT-1', 'PAYMENT_INSTRUCTION', b'payment-one')
        contract = self.add_document('CONTRACT-1', 'COMMERCIAL_CONTRACT', b'contract-one')
        self.db.add(models.FieldVerification(task_id=self.task.id, doc_id=contract.id, field_key='purpose',
            status=models.VerificationStatus.CONFIRMED, basis_note='旧件人工核实', source_ref='第1页', actor_id=self.maker.id))
        self.task.association_data = {'status': 'saved', 'receipt': {'groups': [{
            'payment_doc_id': payment.id, 'relations': [{'kind': 'payment_contract', 'from_doc_id': payment.id,
                                                        'to_doc_id': contract.id, 'association_status': 'supported'}]}],
            'unassigned_document_ids': []}}
        old_pdf = contract.pdf_file
        removed_id = contract.id
        self.run.input_hash = input_fingerprint(self.task)
        old_hash = self.run.input_hash
        self.db.commit()
        with patch('app.business_review.orchestration.run_and_persist') as run:
            result = self.client.delete(f'/api/tasks/{self.task.task_code}/documents/{removed_id}')
        self.assertEqual(result.status_code, 200, result.text)
        run.assert_not_called()
        self.assertNotIn(removed_id, [item.id for item in self.task.documents])
        self.assertTrue(self.task.needs_recheck)
        self.assertEqual(self.run.input_hash, old_hash)
        self.assertNotEqual(input_fingerprint(self.task), old_hash)
        self.assertEqual(self.task.association_data['receipt']['groups'][0]['relations'], [])
        audit = self.db.query(models.BusinessReviewEvent).filter_by(action='supplement').one()
        old = audit.detail['previous_documents'][0]
        self.assertEqual(old['pdf_file'], old_pdf)
        self.assertEqual(old['field_verifications'][0]['basis_note'], '旧件人工核实')
        self.assertTrue((self.uploads / '/'.join(old_pdf.split('/')[1:])).is_file())
        # Checker can still open the old original through the existing snapshot authorization.
        self.user = self.checker
        preview = self.client.get('/' + old_pdf)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.content, b'contract-one')

    def test_only_owner_and_editable_stage_may_delete(self):
        url = f'/api/tasks/{self.task.task_code}/documents/{self.document.id}'
        self.user = self.other
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.user = self.checker
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.user = self.maker
        for state in (models.TaskStatus.TO_RECHECK, models.TaskStatus.COMPLETED):
            self.task.status = state
            self.db.commit()
            self.assertEqual(self.client.delete(url).status_code, 409)
        self.assertEqual(len(self.task.documents), 1)

    def test_new_and_replacement_are_saved_using_receipts_without_review(self):
        for replacement in (None, self.document.doc_code):
            name = 'new-source' if replacement is None else 'replacement-source'
            incoming = self.add_document(name, 'DRAWDOWN_INSTRUCTION', name.encode())
            path = incoming.pdf_file
            receipt = incoming.fields['_parsing']
            self.task.documents.remove(incoming)
            self.db.flush()
            self.db.commit()
            with patch('app.business_review.supplements.verified_document', return_value=(
                    {'purpose': name, '_parsing': {**receipt, 'run_id': 'isolated-receipt'}}, {})), \
                 patch('app.business_review.orchestration.run_and_persist') as run:
                response = self.client.post(f'/api/tasks/{self.task.task_code}/supplement', json={
                    'input_digest': supplement_input_digest(self.task), 'documents': [{
                        'doc_code': name, 'type_code': 'DRAWDOWN_INSTRUCTION', 'pdf_file': path,
                        'fields': {}, 'parse_run_id': 'isolated-receipt', 'replaces_doc_code': replacement}]})
            self.assertEqual(response.status_code, 200, response.text)
            run.assert_not_called()
            self.assertEqual(len(self.task.documents), 2)
            if replacement:
                self.assertEqual(self.document.fields['purpose'], name)
                self.assertEqual(self.document.pdf_file, path)
                audits = self.db.query(models.BusinessReviewEvent).filter_by(action='supplement').all()
                self.assertEqual(audits[-1].detail['changes'][0]['previous_document']['fields']['purpose'], '旧用途')
        self.assertEqual(self.db.query(models.BusinessReviewRun).count(), 1)
        self.assertTrue(self.task.needs_recheck)

    def test_added_payment_gets_editable_group_without_losing_saved_associations(self):
        first = self.add_document('PAYMENT-1', 'PAYMENT_INSTRUCTION', b'first-payment')
        contract = self.add_document('CONTRACT-1', 'COMMERCIAL_CONTRACT', b'contract')
        self.task.association_data = {'status': 'saved', 'receipt': {'groups': [{
            'payment_doc_id': first.id, 'relations': [{'kind': 'payment_contract', 'from_doc_id': first.id,
                'to_doc_id': contract.id, 'association_status': 'supported', 'reason': '已保存原关联'}]}],
            'unassigned_document_ids': []}}
        incoming = self.add_document('SOURCE-PI', 'PAYMENT_INSTRUCTION', b'new-payment')
        path, parsing = incoming.pdf_file, incoming.fields['_parsing']
        self.task.documents.remove(incoming)
        self.db.flush()
        self.db.commit()
        with patch('app.business_review.supplements.verified_document', return_value=(
                {'purpose': '新增支付', '_parsing': {**parsing, 'run_id': 'isolated-receipt'}}, {})), \
             patch('app.business_review.orchestration.run_and_persist') as run:
            added = self.client.post(f'/api/tasks/{self.task.task_code}/supplement', json={
                'input_digest': supplement_input_digest(self.task), 'documents': [{
                    'doc_code': 'SOURCE-PI', 'type_code': 'PAYMENT_INSTRUCTION', 'pdf_file': path,
                    'fields': {}, 'parse_run_id': 'isolated-receipt'}]})
            self.assertEqual(added.status_code, 200, added.text)
            expected = {doc.id for doc in self.task.documents if doc.type_code == models.DocumentType.PAYMENT_INSTRUCTION}
            shown = self.client.get(f'/api/tasks/{self.task.task_code}/associations')
            self.assertEqual(shown.status_code, 200, shown.text)
            groups = shown.json()['groups']
            with self.subTest('association dialog includes the added payment'):
                self.assertEqual({group['payment_doc_id'] for group in groups}, expected)
            self.assertEqual(next(group for group in groups if group['payment_doc_id'] == first.id)['material_doc_ids'], [contract.id])
            for new_group in groups:
                if new_group['payment_doc_id'] != first.id:
                    self.assertEqual(new_group['material_doc_ids'], [])
            # Save the real dialog payload, then verify both PI groups survive the
            # same basis-matched reuse path the following review will consume.
            saved = self.client.put(f'/api/tasks/{self.task.task_code}/associations', json={
                'confirm': True, 'groups': [{'payment_doc_id': group['payment_doc_id'],
                    'material_doc_ids': [contract.id]} for group in groups]})
            self.assertEqual(saved.status_code, 200, saved.text)
            from app.business_review.transaction_groups import resolve_groups
            receipt = resolve_groups(self.task, run_models=False)
            with self.subTest('saving the dialog cannot freeze an incomplete current receipt'):
                self.assertEqual({group['payment_doc_id'] for group in receipt['groups']}, expected)
        run.assert_not_called()

    def test_removed_payment_is_not_restored_as_an_editable_group(self):
        first = self.add_document('PAYMENT-1', 'PAYMENT_INSTRUCTION', b'first-payment')
        second = self.add_document('PAYMENT-2', 'PAYMENT_INSTRUCTION', b'second-payment')
        self.task.association_data = {'status': 'saved', 'receipt': {'groups': [
            {'payment_doc_id': item.id, 'relations': []} for item in (first, second)]}}
        self.db.commit()
        old_findings = self.run.findings
        removed = self.client.delete(f'/api/tasks/{self.task.task_code}/documents/{first.id}')
        self.assertEqual(removed.status_code, 200, removed.text)
        shown = self.client.get(f'/api/tasks/{self.task.task_code}/associations')
        self.assertEqual(shown.status_code, 200, shown.text)
        self.assertEqual([group['payment_doc_id'] for group in shown.json()['groups']], [second.id])
        self.assertEqual([group['payment_doc_id'] for group in self.task.association_data['receipt']['groups']], [second.id])
        self.assertEqual(self.run.findings, old_findings)

    def test_shared_association_save_keeps_pending_edits_and_starts_only_if_explicit(self):
        first = self.add_document('PAYMENT-1', 'PAYMENT_INSTRUCTION', b'first')
        second = self.add_document('PAYMENT-2', 'PAYMENT_INSTRUCTION', b'second')
        contract = self.add_document('CONTRACT-1', 'COMMERCIAL_CONTRACT', b'contract')
        self.task.association_data = {'pending_review_changes': {'doc_codes': ['DRAWDOWN-1'], 'field_keys': ['purpose']}}
        self.db.commit()
        payload = {'confirm': True, 'groups': [{'payment_doc_id': item.id, 'material_doc_ids': [contract.id]}
                                               for item in (first, second)]}
        with patch('app.business_review.orchestration.run_and_persist') as run:
            result = self.client.put(f'/api/tasks/{self.task.task_code}/associations', json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        run.assert_not_called()
        self.assertEqual([group['material_doc_ids'] for group in result.json()['groups']], [[contract.id], [contract.id]])
        self.assertIn('DRAWDOWN-1', self.task.association_data['pending_review_changes']['doc_codes'])
        self.assertTrue(self.task.association_data['pending_review_changes']['association_changed'])
        with patch('app.business_review.orchestration.run_and_persist') as run:
            continued = self.client.put(f'/api/tasks/{self.task.task_code}/associations', json={**payload, 'run_review': True})
        self.assertEqual(continued.status_code, 200, continued.text)
        run.assert_called_once()


if __name__ == '__main__':
    unittest.main()
