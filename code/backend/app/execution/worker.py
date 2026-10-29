"""Independent worker entry point; run against the same candidate/config as API."""
from ..config import settings
from ..database import engine, verify_business_schema
from .queue import QUEUE, get_worker_app


def main():
    if settings.BUSINESS_EXECUTION_MODE != 'postgres':
        raise RuntimeError('Production worker requires PostgreSQL; isolated tests use their own harness')
    verify_business_schema(engine)
    from ..business_review.execution import register_handlers
    register_handlers()
    from ..parsing.jobs import register_handlers as register_parsing
    from .submission import register_handlers as register_submission
    register_parsing()
    register_submission()
    import asyncio
    import sys
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    app = get_worker_app(engine)
    app.run_worker(queues=[QUEUE], concurrency=settings.BUSINESS_WORKER_CONCURRENCY,
        update_heartbeat_interval=10, stalled_worker_timeout=settings.BUSINESS_STALLED_HEARTBEAT_SECONDS,
        delete_jobs='never')


if __name__ == '__main__':
    main()
