import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.database import Base
from app.assistant_models import AssistantEvent, AssistantRun
from app.config import settings
from app.database import get_db
from app.assistant_field_writes import execute_field_write
from app.privacy.projection import Projection, task_projection


class PrivacyProjectionTests(unittest.TestCase):
    def test_subject_payload_compact_definitions_mask_opaque_identity_values(self):
        source = {'privacy_enabled': True, 'documents': [{'doc_code': 'PG-1',
            'fields': {'pg_field_1': '林晓青', 'pg_field_2': 'Unlabelled Person', 'pg_field_3': '100.00'},
            'field_definitions': [
                {'key': 'pg_field_1', 'label': '保證人姓名'},
                {'key': 'pg_field_2', 'source_definition': {'valueKind': 'party_name'}},
                {'key': 'pg_field_3', 'label': '金额'}],
            'sources': {'pg_field_1': {'text': '林晓青签署'},
                        'pg_field_2': {'text': 'Unlabelled Person signed'}}}]}
        projection = Projection('subject-test')
        masked = projection.project(source)
        serialized = json.dumps(masked, ensure_ascii=False)
        self.assertNotIn('林晓青', serialized)
        self.assertNotIn('Unlabelled Person', serialized)
        self.assertEqual(masked['documents'][0]['fields']['pg_field_3'], '100.00')
        self.assertEqual(projection.transform(masked, restore=True), source)

    def test_document_frozen_definition_and_parsed_field_lists(self):
        definition = {'document_types': [{'code': 'PG', 'fields': [
            {'key': 'pg_field_8', 'source_definition': {'valueKind': 'party_name'}}]}]}
        source = {'documents': [{'doc_code': 'A', 'type_code': 'PG',
            'review_definition': definition, 'fields': [{'key': 'pg_field_8', 'value': 'Jane Q Doe'}]}]}
        projection = Projection('case')
        masked = projection.project(source)
        self.assertNotIn('Jane Q Doe', json.dumps(masked))
        self.assertEqual(projection.transform(masked, restore=True), source)

    def test_task_current_value_uses_nested_machine_label_and_local_definition(self):
        doc = SimpleNamespace(doc_code='A', type_code='PG', fields={
            'pg_field_8': 'Changed Person', 'pg_field_9': 'Other Person', '_parsing': {
                'fields': {'pg_field_8': {'machine': {'label': '保證人', 'value': 'Old Person'}}},
                'review_definition': {'document_types': [{'code': 'PG', 'fields': [
                    {'key': 'pg_field_9', 'source_definition': {'valueKind': 'party_name'}}]}]}}})
        task = SimpleNamespace(task_code='case', borrower='', documents=[doc], association_data={})
        projection = task_projection(task)
        masked = projection.project(doc.fields)
        for name in ['Changed Person', 'Other Person', 'Old Person']:
            self.assertNotIn(name, json.dumps(masked))
        self.assertEqual(projection.transform(masked, restore=True), doc.fields)

    def test_local_identifier_formats_and_alias_projection_are_stable(self):
        source = {'source': '香港證件 A123456(7)；宏海有限責任公司；North Star PLC',
                  'buyer': 'Mary Q Doe', 'amount': '2000.00'}
        projection = Projection('case')
        masked = projection.project(source)
        for literal in ['A123456(7)', '宏海有限責任公司', 'North Star PLC', 'Mary Q Doe']:
            self.assertNotIn(literal, json.dumps(masked, ensure_ascii=False))
        self.assertEqual(masked['amount'], '2000.00')
        self.assertEqual(projection.project(masked), masked)
        self.assertEqual(projection.transform(masked, restore=True), source)

    def test_original_text_discovers_labeled_people_outside_field_values(self):
        source = {'original_text': '保证人：陈小明\n董事：林小青\nPassport No: A123456789\n手机号13812345678\nEmail: me@example.com'}
        projection = Projection('case')
        masked = projection.project(source)
        for literal in ['陈小明', '林小青', 'A123456789', '13812345678', 'me@example.com']:
            self.assertNotIn(literal, masked['original_text'])
        self.assertEqual(projection.transform(masked, restore=True), source)
        self.assertEqual(projection.receipt['coverage_status'], 'partial')

    def test_cross_file_identity_aliases_preserve_values_and_roles(self):
        source = {'documents': [
            {'fields': {'guarantor_name': 'Alice Example', 'borrower': 'Ocean Limited', 'amount': '100.00'}},
            {'fields': {'guarantor_name': 'Bob Example', 'borrower': 'Ocean Limited', 'amount': '100.00'}}],
            'quote': 'Alice Example guarantees Ocean Limited, while Bob Example signs separately.'}
        projection = Projection('case-1')
        masked = projection.project(source)
        text = json.dumps(masked)
        for name in ['Alice Example', 'Bob Example', 'Ocean Limited']:
            self.assertNotIn(name, text)
        self.assertEqual(masked['documents'][0]['fields']['borrower'], masked['documents'][1]['fields']['borrower'])
        self.assertNotEqual(masked['documents'][0]['fields']['guarantor_name'], masked['documents'][1]['fields']['guarantor_name'])
        self.assertEqual(masked['documents'][0]['fields']['amount'], '100.00')
        self.assertEqual(projection.transform(masked, restore=True), source)

    def test_case_scope_and_opaque_imported_field_labels(self):
        source = {'fields': {'cgt_field_9': 'Alice Example', '_parsing': {'fields': {
            'cgt_field_9': {'machine': {'label': '担保人名称', 'value': 'Alice Example'}}}}}}
        first = Projection('a').project(source)
        second = Projection('b').project(source)
        self.assertNotIn('Alice Example', json.dumps(first))
        self.assertNotEqual(first['fields']['cgt_field_9'], second['fields']['cgt_field_9'])

    def test_working_value_uses_machine_field_label_even_after_value_changed(self):
        source = {'documents': [{'doc_code': 'A', 'fields': {'pg_field_5': 'Changed Name'},
            'machine_fields': {'pg_field_5': {'label': '保证人名称', 'value': 'Original Name'}}}]}
        masked = Projection('case').project(source)
        self.assertNotIn('Changed Name', json.dumps(masked))
        self.assertNotIn('Original Name', json.dumps(masked))


class AssistantFillTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_engine('sqlite:///' + self.temp.name + '/test.db')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine, expire_on_commit=False)
        self.user = models.User(username='fill-owner', display_name='Owner', role=models.Role.OPERATOR, hashed_password='unused')
        self.other = models.User(username='fill-other', display_name='Other', role=models.Role.OPERATOR, hashed_password='unused')
        self.db.add_all([self.user, self.other]); self.db.flush()
        self.task = models.ReviewTask(task_code='FILL-TEST', borrower='Example', drawdown_currency='USD',
            submitted_by=self.user.id, association_data={'_review_config': {'assistant_fill_enabled': True}})
        self.task.documents = [models.Document(doc_code='A', type_code=models.DocumentType.COMMERCIAL_CONTRACT, fields={'seller': 'Before', 'amount': '10.00'}),
                               models.Document(doc_code='B', type_code=models.DocumentType.COMMERCIAL_CONTRACT, fields={'seller': 'Before', 'amount': '20.00'})]
        self.db.add(self.task); self.db.commit()
        self.session = SimpleNamespace(id=1, task_code=self.task.task_code)
        self.run_scope = patch('app.assistant_field_writes.run_task_code', return_value=self.task.task_code)
        self.run_scope.start()

    def tearDown(self):
        self.run_scope.stop(); self.db.close(); self.engine.dispose(); self.temp.cleanup()

    def call(self, **kwargs):
        return execute_field_write(self.db, self.session, self.user, 'run1', {'action': 'fill_case_fields', 'reason': '用户要求改正卖方', **kwargs})

    def test_batch_write_undo_and_no_human_confirmation(self):
        receipt = self.call(changes=[{'doc_code': 'A', 'field_key': 'seller', 'value': 'After'},
                                     {'doc_code': 'B', 'field_key': 'seller', 'value': 'After'}], request_id='tool1')
        self.assertEqual(receipt['written_count'], 2)
        self.assertEqual([doc.fields['seller'] for doc in self.task.documents], ['After', 'After'])
        self.assertEqual(self.db.query(models.FieldVerification).count(), 0)
        self.assertTrue(self.task.needs_recheck)
        replay = self.call(changes=[{'doc_code': 'A', 'field_key': 'seller', 'value': 'After'},
                                    {'doc_code': 'B', 'field_key': 'seller', 'value': 'After'}], request_id='tool1')
        self.assertTrue(replay['replayed'])
        self.call(action='undo_case_fields', batch_id=receipt['batch_id'])
        self.assertEqual([doc.fields['seller'] for doc in self.task.documents], ['Before', 'Before'])

    def test_live_switch_and_wrong_owner_reject(self):
        self.task.association_data = {'_review_config': {'assistant_fill_enabled': False}}
        self.db.commit()
        with self.assertRaises(HTTPException) as caught:
            self.call(changes=[{'doc_code': 'A', 'field_key': 'seller', 'value': 'After'}])
        self.assertEqual(caught.exception.status_code, 403)
        self.user = self.other
        with self.assertRaises(HTTPException):
            self.call(changes=[{'doc_code': 'A', 'field_key': 'seller', 'value': 'After'}])

    def test_undo_restores_only_source_captured_for_same_original(self):
        doc = self.task.documents[0]
        source = {'page': 2, 'bbox': [0.1, 0.2, 0.3, 0.4], 'method': 'ocr'}
        doc.fields = {**doc.fields, '_parsing': {'source_sha256': 'a' * 64}}
        doc.field_sources = {'seller': source}
        self.db.commit()
        changed = self.call(changes=[{'doc_code': 'A', 'field_key': 'seller', 'value': 'Test Value'}])
        self.assertNotIn('seller', doc.field_sources)
        undone = self.call(action='undo_case_fields', batch_id=changed['batch_id'])
        self.assertEqual(doc.fields['seller'], 'Before')
        self.assertEqual(doc.field_sources['seller'], source)
        self.assertTrue(undone['changes'][0]['source_restored'])
        self.assertTrue(self.task.needs_recheck)
        self.assertEqual(self.db.query(models.FieldVerification).count(), 0)

    def test_undo_does_not_restore_source_for_replaced_original_or_legacy_batch(self):
        for legacy in [False, True]:
            with self.subTest(legacy=legacy):
                doc = self.task.documents[0]
                doc.fields = {**doc.fields, 'seller': 'Before', '_parsing': {'source_sha256': 'a' * 64}}
                doc.field_sources = {'seller': {'page': 1, 'bbox': [0.1, 0.2, 0.3, 0.4]}}
                self.db.commit()
                changed = self.call(changes=[{'doc_code': 'A', 'field_key': 'seller', 'value': 'Test Value'}])
                if legacy:
                    data = json.loads(json.dumps(self.task.association_data))
                    original = next(b for b in data['_assistant_field_batches'] if b['id'] == changed['batch_id'])
                    original['changes'][0].pop('old_source')
                    original['changes'][0].pop('source_sha256')
                    self.task.association_data = data
                else:
                    doc.fields = {**doc.fields, '_parsing': {'source_sha256': 'b' * 64}}
                self.db.commit()
                undone = self.call(action='undo_case_fields', batch_id=changed['batch_id'])
                self.assertEqual(doc.fields['seller'], 'Before')
                self.assertNotIn('seller', doc.field_sources)
                self.assertFalse(undone['changes'][0]['source_restored'])

    def test_undo_never_overwrites_later_edits(self):
        receipt = self.call(changes=[{'doc_code': 'A', 'field_key': 'seller', 'value': 'After'}])
        self.task.documents[0].fields = {**self.task.documents[0].fields, 'seller': 'Later'}
        self.db.commit()
        with self.assertRaises(HTTPException) as caught:
            self.call(action='undo_case_fields', batch_id=receipt['batch_id'])
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.task.documents[0].fields['seller'], 'Later')

    def test_protected_or_unknown_field_cannot_be_written(self):
        for key in ['_parsing', 'not_a_real_field']:
            with self.assertRaises(HTTPException):
                self.call(changes=[{'doc_code': 'A', 'field_key': key, 'value': 'bad'}])

    def test_authenticated_workspace_callback_masks_reads_and_checks_live_switch(self):
        from app.routers.assistant_workspace import router
        from pathlib import Path
        self.task.association_data = {'_review_config': {'assistant_fill_enabled': True, 'privacy_enabled': True}}
        room = models.AssistantSession(user_id=self.user.id, task_code=self.task.task_code)
        self.db.add(room); self.db.flush()
        run_id = 'a' * 32
        self.db.add(AssistantRun(id=run_id, session_id=room.id, user_id=self.user.id, client_message_id='test',
            request_hash='b' * 64, status='running', expires_at=datetime.now(timezone.utc)+timedelta(minutes=5)))
        self.db.commit()
        app = FastAPI(); app.include_router(router, prefix='/api/assistant/v1')
        def db_session():
            with Session(self.engine) as db:
                yield db
        app.dependency_overrides[get_db] = db_session
        token = jwt.encode({'aud':'assistant-workspace','run_id':run_id,'session_id':room.id,'user_id':self.user.id,
                            'exp':datetime.now(timezone.utc)+timedelta(minutes=5)}, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
        with patch('app.privacy.projection._path', side_effect=lambda key: Path(self.temp.name)/(key+'.json')), TestClient(app) as client:
            headers = {'Authorization': 'Bearer '+token}
            response = client.post('/api/assistant/v1/workspace/execute', headers=headers, json={
                'action':'fill_case_fields','reason':'用户明确更正','changes':[{'doc_code':'A','field_key':'seller','value':'Ocean Limited'}]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn('Ocean Limited', response.text)
            self.db.refresh(self.task)
            self.task.association_data = {'_review_config': {'assistant_fill_enabled':False,'privacy_enabled':True}}
            self.db.commit()
            denied = client.post('/api/assistant/v1/workspace/execute', headers=headers, json={
                'action':'fill_case_fields','reason':'用户明确更正','changes':[{'doc_code':'A','field_key':'seller','value':'Other'}]})
            self.assertEqual(denied.status_code,403)


if __name__ == '__main__':
    unittest.main()
