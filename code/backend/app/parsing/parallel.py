"""One bounded pool per parsing phase; receipts and callbacks stay in the parent."""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from contextlib import contextmanager
from queue import Queue, Empty
from threading import BoundedSemaphore, Lock
import time


_ai_request_initialization_lock=Lock()
_ai_request_gate=None
_ai_request_capacity=None


@contextmanager
def ai_request_slot(cfg):
    """One lazily configured HTTP limit shared by every file in this process.

    Initialize once from the first requesting ParserSettings. Changing the
    setting requires a worker restart, rather than replacing an occupied gate.
    Acquire only at the actual provider HTTP boundary, never around a phase.
    """
    global _ai_request_gate,_ai_request_capacity
    with _ai_request_initialization_lock:
        if _ai_request_gate is None:
            _ai_request_capacity=cfg.ai_request_concurrency
            _ai_request_gate=BoundedSemaphore(_ai_request_capacity)
        gate=_ai_request_gate
        capacity=_ai_request_capacity
    started=time.perf_counter()
    with gate:
        yield dict(capacity=capacity,wait_seconds=round(time.perf_counter()-started,6))


def run_phase(items, work, *, progress=None, max_workers=4):
    """Call work(index, item, emit); emit never touches the parent's DB/provider."""
    started=time.perf_counter()
    events=Queue()
    lock=Lock()
    in_flight=0
    peak=0
    results=[None]*len(items)
    receipts=[None]*len(items)

    def execute(index,item):
        nonlocal in_flight,peak
        begin=time.perf_counter()
        with lock:
            in_flight+=1
            peak=max(peak,in_flight)
            events.put((index,'started',{}))
        try:
            value=work(index,item,lambda **event:events.put((index,'progress',event)))
            return value,dict(index=index,started_offset_seconds=round(begin-started,6),
                finished_offset_seconds=round(time.perf_counter()-started,6),
                seconds=round(time.perf_counter()-begin,6))
        finally:
            with lock:
                in_flight-=1
                events.put((index,'finished',{}))

    with ThreadPoolExecutor(max_workers=max_workers,thread_name_prefix='parse-phase') as pool:
        futures=[pool.submit(copy_context().run,execute,index,item) for index,item in enumerate(items)]
        finished=0
        while finished<len(items):
            try:
                index,kind,event=events.get(timeout=.1)
            except Empty:
                continue
            if kind=='finished':
                finished+=1
            if progress:
                progress(index,kind,event)
        for index,future in enumerate(futures):
            results[index],receipts[index]=future.result()
    return results,dict(max_workers=max_workers,peak=peak,seconds=round(time.perf_counter()-started,6),
                        groups=receipts)
