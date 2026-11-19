import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app import models
from app.assistant_models import AssistantMember
from app.assistant_collaboration import admit_run, run_task_code, selected_task_code
from app.assistant_schemas import AssistantChatIn
from app.assistant_workspace import execute_operation
from tests import test_assistant_api as baseline

class CrossCaseTests(unittest.TestCase):
    def setUp(self):
        baseline.AssistantApiTests.setUp(self)
        with self.session_factory() as db:
            db.add(models.ReviewTask(task_code='SECOND', borrower='Other', drawdown_currency='USD', drawdown_amount=100, submitted_by=self.reviewer_id))
            room=models.AssistantSession(user_id=self.reviewer_id, title='History', task_code='REVIEWER-ONLY')
            db.add(room); db.commit(); self.room=room.id
    def tearDown(self): baseline.AssistantApiTests.tearDown(self)

    def test_case_frozen_per_run_and_reader_not_session(self):
        with self.session_factory() as db:
            room=db.get(models.AssistantSession,self.room); user=db.get(models.User,self.reviewer_id)
            payload=AssistantChatIn(content='Compare',task_code='SECOND',client_message_id='cross-one')
            run,created=admit_run(db,user,room,payload)
            self.assertTrue(created);self.assertEqual(room.task_code,'REVIEWER-ONLY')
            self.assertEqual(run_task_code(db,run.id,room),'SECOND')
            with patch('app.assistant_business_reader.read_business',side_effect=lambda d,s,u,o:s.task_code):
                self.assertEqual(execute_operation(db,room,user,run.id,{'action':'read_business'}),'SECOND')
            same,created=admit_run(db,user,room,payload)
            self.assertFalse(created);self.assertEqual(same.id,run.id)
            with self.assertRaises(HTTPException):
                admit_run(db,user,room,AssistantChatIn(content='Compare',task_code='REVIEWER-ONLY',client_message_id='cross-one'))

    def test_shared_or_unauthorized_case_change_rejected(self):
        with self.session_factory() as db:
            room=db.get(models.AssistantSession,self.room);user=db.get(models.User,self.reviewer_id)
            with self.assertRaises(HTTPException) as e:
                selected_task_code(db,user,room,AssistantChatIn(content='x',task_code='MISSING'))
            self.assertEqual(e.exception.status_code,404)
            db.add(AssistantMember(session_id=room.id,user_id=self.operator_id,invited_by=user.id));db.commit()
            with self.assertRaises(HTTPException) as e:
                selected_task_code(db,user,room,AssistantChatIn(content='x',task_code='SECOND'))
            self.assertEqual(e.exception.status_code,409)

    def test_private_stream_admits_other_case(self):
        from app.routers.assistant import _admit_stream_message
        with self.session_factory() as db:
            user=db.get(models.User,self.reviewer_id)
            _,code,_=_admit_stream_message(self.room,AssistantChatIn(content='x',task_code='SECOND'),db,user)
            self.assertEqual(code,'SECOND')

    def test_invite_does_not_disclose_prior_cross_case_history(self):
        from app.routers.assistant_collaboration import invite, MemberIn
        with self.session_factory() as db:
            room=db.get(models.AssistantSession,self.room);user=db.get(models.User,self.reviewer_id)
            admit_run(db,user,room,AssistantChatIn(content='x',task_code='SECOND'))
            with self.assertRaises(HTTPException) as e:
                invite(self.room,MemberIn(user_id=self.operator_id),db,user)
            self.assertEqual(e.exception.status_code,409)
