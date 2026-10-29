"""Read-only real PG/async connector check, using private environment injection."""
import asyncio
import json
import logging
import sys


async def check():
    from app.config import settings
    from app.database import engine, verify_business_schema
    from app.execution.queue import QUEUE, TASK, get_queue_app, get_worker_app
    verify_business_schema(engine)
    app = get_worker_app(engine)
    try:
        async with app.open_async():
            actual = await app.connector.execute_query_one_async('SELECT current_schema() AS schema')
            assert actual['schema'] == settings.BUSINESS_DATABASE_SCHEMA
            stalled = await app.job_manager.get_stalled_jobs(
                queue=QUEUE, task_name=TASK,
                seconds_since_heartbeat=settings.BUSINESS_STALLED_HEARTBEAT_SECONDS)
            assert isinstance(stalled, list)
            assert TASK in app.tasks and 'hbcn.recover_stalled' in app.tasks
            print(json.dumps(dict(check='async_worker_connection_and_native_stalled_query',
                schema=actual['schema'], connector=type(app.connector).__name__,
                producer_connector=type(get_queue_app(engine).connector).__name__,
                native_stalled_count=len(stalled), worker_started=False, business_rows_written=0)))
    finally:
        engine.dispose()


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(asyncio.wait_for(check(), timeout=35))
    except Exception as exc:
        print(json.dumps(dict(check='async_worker_connection', error_type=type(exc).__name__)))
        raise SystemExit(1) from None
