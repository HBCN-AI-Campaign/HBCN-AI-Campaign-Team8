"""The queue pool budget must leave room for Procrastinate's separate listener."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sqlalchemy.engine import make_url

from app.execution import queue


class WorkerQueueConnectionBudgetTests(unittest.TestCase):
    def test_worker_queue_pool_accounts_for_listener(self):
        engine = SimpleNamespace(
            dialect=SimpleNamespace(name='postgresql'),
            url=make_url('postgresql+psycopg2://user:password@localhost/example'),
        )
        for concurrency, expected_pool_max in ((1, 2), (2, 3)):
            with self.subTest(concurrency=concurrency):
                settings = SimpleNamespace(
                    BUSINESS_DATABASE_SCHEMA='hbcn_business_test',
                    BUSINESS_WORKER_CONCURRENCY=concurrency,
                )
                with (patch.object(queue, 'settings', settings),
                      patch.object(queue.procrastinate, 'PsycopgConnector') as connector,
                      patch.object(queue.procrastinate, 'App'),
                      patch.object(queue, '_register_tasks')):
                    queue.get_worker_app.__wrapped__(engine)

                self.assertEqual(connector.call_args.kwargs['min_size'], 1)
                self.assertEqual(connector.call_args.kwargs['max_size'], expected_pool_max)
