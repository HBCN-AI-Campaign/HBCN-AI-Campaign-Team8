"""Stage handlers and an ephemeral queue lease for fencing result writes."""
from contextvars import ContextVar

_handlers = {}
current_job = ContextVar('hbcn_current_job', default=None)


def register_handler(stage, handler):
    if stage not in {'parse', 'submit', 'review', 'refresh'}:
        raise ValueError('Unsupported execution stage')
    if stage in _handlers and _handlers[stage] is not handler:
        raise ValueError(f'Execution handler already registered: {stage}')
    _handlers[stage] = handler


def get_handler(stage):
    try:
        return _handlers[stage]
    except KeyError:
        raise RuntimeError(f'Execution handler is not installed: {stage}') from None
