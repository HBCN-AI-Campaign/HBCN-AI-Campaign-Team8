"""Procrastinate owns scheduling, heartbeats, retries and terminal job state."""
from functools import lru_cache
import json

import procrastinate
from procrastinate.contrib.sqlalchemy import SQLAlchemyPsycopg2Connector
from procrastinate.jobs import Status
from procrastinate.retry import RetryStrategy

from ..config import settings

QUEUE = 'hbcn_business'
TASK = 'hbcn.execute'


class ExecutionRetry(RetryStrategy):
    def get_retry_decision(self, *, exception, job):
        from .service import ExecutionFailure
        if isinstance(exception, ExecutionFailure):
            detail = json.loads(str(exception))
            if detail.get('category') == 'input_version':
                return None
        return super().get_retry_decision(exception=exception, job=job)


@lru_cache(maxsize=8)
def get_queue_app(engine):
    if engine.dialect.name == 'sqlite':
        if settings.BUSINESS_EXECUTION_MODE != 'isolated_test':
            raise RuntimeError('The in-memory queue adapter is for isolated tests only')
        from procrastinate.testing import InMemoryConnector
        app = procrastinate.App(connector=InMemoryConnector())
        app.open()
    else:
        app = procrastinate.App(connector=SQLAlchemyPsycopg2Connector())
        app.open(engine)
    return _register_tasks(app, engine)


@lru_cache(maxsize=8)
def get_worker_app(engine):
    """Async worker access to the same database/schema/queue as SQL acceptance."""
    if engine.dialect.name == 'sqlite':
        return get_queue_app(engine)
    connector = procrastinate.PsycopgConnector(
        conninfo=engine.url.set(drivername='postgresql').render_as_string(hide_password=False),
        kwargs={'options': f'-csearch_path={settings.BUSINESS_DATABASE_SCHEMA},pg_catalog'},
        # Procrastinate keeps LISTEN/NOTIFY on a separate connection outside this pool.
        min_size=1, max_size=settings.BUSINESS_WORKER_CONCURRENCY + 1)
    return _register_tasks(procrastinate.App(connector=connector), engine)


def _register_tasks(app, engine):

    @app.task(name=TASK, queue=QUEUE, pass_context=True,
              retry=(ExecutionRetry(max_attempts=settings.BUSINESS_MAX_ATTEMPTS - 1, wait=5)
                     if settings.BUSINESS_MAX_ATTEMPTS > 1 else False))
    def execute(context, *, execution_id):
        from .service import execute_request
        return execute_request(engine, context, execution_id)

    @app.periodic(cron='* * * * *')
    @app.task(name='hbcn.recover_stalled', queue=QUEUE, queueing_lock='hbcn.recover_stalled')
    async def recover_stalled(timestamp):
        await recover_stalled_jobs(app)

    return app


async def recover_stalled_jobs(app):
    """A live worker's long AI call is never a reason to reclaim its job."""
    jobs = await app.job_manager.get_stalled_jobs(queue=QUEUE, task_name=TASK,
        seconds_since_heartbeat=settings.BUSINESS_STALLED_HEARTBEAT_SECONDS)
    for job in jobs:
        if job.attempts + 1 < settings.BUSINESS_MAX_ATTEMPTS:
            await app.job_manager.retry_job(job)
        else:
            await app.job_manager.finish_job(job, Status.FAILED, delete_job=False)
