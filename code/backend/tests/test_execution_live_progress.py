"""Progress is independently readable while final business results stay private."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
from app.models import ExecutionRequest
from app.execution.progress import ProgressRecorder
from app.execution.service import _project_facts


class LiveProgressTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        with Session(self.engine) as db, db.begin():
            db.add(ExecutionRequest(id='a' * 32, owner_id=1, stage='review', batch_id='fixture',
                input_version='fixture', idempotency_key='fixture', job_id=1,
                payload={'immutable': True}, result={'input_hash': 'unchanged'}))

    def test_progress_survives_independent_read_without_findings_or_input_changes(self):
        recorder = ProgressRecorder(self.engine, 'a' * 32)
        recorder.report('review_groups', '正在核对材料', total=3, completed=0, active=[])
        recorder.report('review_groups', '正在核对材料', total=3, completed=0,
            active=[{'id': '0', 'label': '合同与发票金额核对', 'materials': ['合同.pdf', '发票.pdf']}])
        # Read from a different Session before any business result is published.
        with Session(self.engine) as db:
            row = db.get(ExecutionRequest, 'a' * 32)
            self.assertEqual(row.payload, {'immutable': True})
            self.assertEqual(row.result['input_hash'], 'unchanged')
            self.assertNotIn('findings', row.result)
            self.assertEqual(row.result['progress']['active'][0]['materials'], ['合同.pdf', '发票.pdf'])
            progress = db.execute(select(ExecutionRequest.result['progress'].label('progress'))).first()
            projected = _project_facts(SimpleNamespace(id=row.id, batch_id=row.batch_id, owner_id=1,
                created_at=row.created_at, payload={}, error=None, job_id=1, stage='review',
                progress=progress.progress), {'status': 'doing', 'attempts': 0}, None)
            self.assertEqual(projected['execution']['progress']['completed'], 0)
        started = recorder.snapshot['started_at']
        recorder.report('review_groups', '正在核对材料', total=3, completed=1, active=[],
            last_completed={'id': '0', 'label': '合同与发票金额核对'})
        recorder.report('mail', '正在更新邮件')
        with Session(self.engine) as db:
            progress = db.get(ExecutionRequest, 'a' * 32).result['progress']
        self.assertEqual(progress['started_at'], started)
        self.assertEqual(progress['phase'], 'mail')
        self.assertNotIn('total', progress)
        self.assertNotIn('active', progress)

    def test_progress_failure_does_not_fail_review_or_keep_retrying(self):
        recorder = ProgressRecorder(self.engine, 'a' * 32)
        with patch('app.execution.service.assert_current_execution', side_effect=RuntimeError('expired')) as fence:
            recorder.report('review_groups', '正在审核', total=1, completed=0)
            recorder.report('saving', '正在保存')
        self.assertEqual(fence.call_count, 1)
        with Session(self.engine) as db:
            self.assertEqual(db.get(ExecutionRequest, 'a' * 32).result, {'input_hash': 'unchanged'})

    def test_fresh_execution_with_json_null_can_record_progress(self):
        with Session(self.engine) as db, db.begin():
            db.get(ExecutionRequest, 'a' * 32).result = None
        ProgressRecorder(self.engine, 'a' * 32).report('preparing', '正在准备审核')
        with Session(self.engine) as db:
            self.assertEqual(db.get(ExecutionRequest, 'a' * 32).result['progress']['phase'], 'preparing')
