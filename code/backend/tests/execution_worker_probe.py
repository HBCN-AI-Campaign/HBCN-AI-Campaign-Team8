"""Synthetic handler for the isolated real-PostgreSQL worker process test."""

import asyncio
import sys
from pathlib import Path
from threading import Event


def main():
    mode, marker = sys.argv[1:3]
    if mode not in {'block', 'complete'}:
        raise ValueError('Unsupported probe mode')
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    from app.business_review import execution as business_execution
    from app.execution import submission, worker
    from app.execution.registry import register_handler
    from app.parsing import jobs as parsing_jobs

    def handle(data):
        if mode == 'block':
            Path(marker).write_text(data['id'], encoding='ascii')
            Event().wait()
        return {'synthetic_probe': 'completed', 'input_version': data['input_version']}

    business_execution.register_handlers = lambda: None
    parsing_jobs.register_handlers = lambda: register_handler('parse', handle)
    submission.register_handlers = lambda: None
    worker.main()


if __name__ == '__main__':
    main()
