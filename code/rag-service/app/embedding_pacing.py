"""Smooth provider traffic across callers, optionally across one Linux host."""
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
import threading
import time

from .request_control import check_cancelled, current_control


class EmbeddingPacer:
    def __init__(self, tokens: int, window: float, state_file: str = ""):
        self.seconds_per_token = window / tokens
        self._lock = threading.Lock()
        self._next_send = 0.0
        self._state_file = Path(state_file) if state_file else None
        if self._state_file is not None and not self._state_file.is_absolute():
            raise ValueError("Embedding limiter state file must use an absolute path")

    @contextmanager
    def _transaction(self):
        if self._state_file is None:
            with self._lock:
                yield time.monotonic(), self._next_send, self._set_next_send
            return

        # Lock a separate file so the state can be replaced atomically.
        # Never hold the lock during sleeps or HTTP calls.
        import fcntl

        state = self._state_file
        lock = state.with_name(state.name + ".lock")
        with lock.open("a", encoding="ascii") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            now = time.monotonic()
            try:
                written, deadline = map(float, state.read_text(encoding="ascii").split())
            except FileNotFoundError:
                written, deadline = 0.0, 0.0
            next_send = deadline if written <= now else 0.0

            def save(deadline):
                temporary = state.with_name(state.name + ".tmp")
                temporary.write_text(f"{now} {deadline}\n", encoding="ascii")
                temporary.replace(state)

            yield now, next_send, save

    def _set_next_send(self, deadline):
        self._next_send = deadline

    def acquire(self, estimated_tokens: int):
        while True:
            check_cancelled()
            with self._transaction() as (now, next_send, save):
                delay = next_send - now
                if delay <= 0:
                    # Idle time never accumulates credits for a burst.
                    save(now + estimated_tokens * self.seconds_per_token)
                    return
            control = current_control.get()
            if control is None:
                time.sleep(delay)
            else:
                control.cancelled.wait(delay)

    def cool_down(self, delay: float):
        with self._transaction() as (now, next_send, save):
            save(max(next_send, now + delay))


@lru_cache(maxsize=16)
def _cached_pacer(provider: str, model: str, tokens: int, window: float, state_file: str):
    return EmbeddingPacer(tokens, window, state_file)


_pacer_creation_lock = threading.Lock()


def shared_pacer(provider: str, model: str, tokens: int, window: float, state_file: str):
    # lru_cache alone can construct two instances on concurrent first use.
    with _pacer_creation_lock:
        return _cached_pacer(provider, model, tokens, window, state_file)
