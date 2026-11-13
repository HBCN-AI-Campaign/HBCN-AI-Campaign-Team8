"""Isolated settings/snapshot/C1 transport; no paid model or network calls."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app import models
from app.database import Base
from app.review_model_settings import DEFAULT_MODEL, MODELS, selected_model, save_model
from app.routers.review_models import read, save, ModelSelection
from app.rule_management.service import capture_snapshot
from app.business_review.rule_settings import snapshot_receipt
from app.business_review.c1 import C1Client, Question, decide


class ReviewModelSettingsTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.actor = SimpleNamespace(id=None)

    def test_selection_persists_and_snapshot_does_not_change_after_save(self):
        self.assertEqual(selected_model(self.db), DEFAULT_MODEL)
        for item in MODELS:
            save_model(self.db, item['id'], self.actor)
            self.db.commit()
            self.assertEqual(read(self.db, self.actor)['model'], item['id'])
        with patch('app.rule_management.service.list_rules', return_value=[]):
            frozen = capture_snapshot(self.db)
        save_model(self.db, DEFAULT_MODEL, self.actor)
        self.db.commit()
        self.assertEqual(frozen['review_model'], 'qwen3.8-flash')
        self.assertEqual(snapshot_receipt(frozen)['review_model'], 'qwen3.8-flash')
        with self.assertRaises(ValueError):
            save_model(self.db, 'qwen3.8-max', self.actor)

    def test_endpoint_put_is_reloaded_by_new_session(self):
        save(ModelSelection(model='glm-5.3'), self.db, self.actor)
        with Session(self.engine) as db:
            self.assertEqual(selected_model(db), 'glm-5.3')

    def test_each_selected_model_reaches_actual_business_transport(self):
        for item in MODELS:
            client = C1Client(review_model=item['id'], allow_escalation=False)
            with patch('app.business_review.c1.run_business_analysis',
                       return_value={'items': [], 'error': 'offline-capture'}) as transport:
                result = decide(json.dumps({'documents': []}), [Question('R04S02', '核对日期')], client)
            self.assertEqual(transport.call_count, 1)
            self.assertEqual(transport.call_args.kwargs['model'], item['id'])
            self.assertEqual(result['items']['R04S02']['model'], item['id'])

    def test_queue_freezes_model_and_separates_model_and_explicit_full_runs(self):
        from app.business_review.execution import enqueue_review
        case = SimpleNamespace(id=91, association_data={}, association_confirmation_required=False,
            submitted_by=1, status=models.TaskStatus.PENDING, needs_recheck=False)
        with patch('app.business_review.execution.eager_load_verifications'), \
             patch('app.business_review.execution.persist_working_values'), \
             patch('app.business_review.execution.input_fingerprint', return_value='same-input'), \
             patch('app.rule_management.service.list_rules', return_value=[]), \
             patch('app.business_review.incremental.code_version', return_value='same-code'), \
             patch('app.business_review.execution.get_execution', return_value={'state': 'completed'}), \
             patch('app.business_review.execution.accept_execution', return_value=SimpleNamespace(id='1', owner_id=1)) as accept:
            enqueue_review(self.db, case, 1)
            first = accept.call_args.kwargs
            save_model(self.db, 'glm-5.3', self.actor)
            enqueue_review(self.db, case, 1)
            second = accept.call_args.kwargs
            self.assertNotEqual(first['batch_id'], second['batch_id'])
            self.assertEqual(first['payload']['rule_settings_snapshot']['review_model'], DEFAULT_MODEL)
            self.assertEqual(second['payload']['rule_settings_snapshot']['review_model'], 'glm-5.3')
            enqueue_review(self.db, case, 1, change_scope={'kind': 'full', 'source_run_id': 1})
            third = accept.call_args.kwargs
            enqueue_review(self.db, case, 1, change_scope={'kind': 'full', 'source_run_id': 2})
            self.assertNotEqual(third['batch_id'], accept.call_args.kwargs['batch_id'])


if __name__ == '__main__':
    unittest.main()
