"""Independent record-provider calls through a caller-owned shared executor.

execute_requests(jobs, fn) must invoke fn independently under ONE shared total
slot budget and return CallResult in input order. It must report jobs' progress
events from its calling/parent thread, never a provider thread. fn does not
mutate documents, attempts, rows, issues or progress. Providers are per call.
Unexpected call exceptions are re-raised on original-order replay, preserving
the current non-ParseError semantics. Successful output survives close errors.
"""
from dataclasses import dataclass


@dataclass
class CallResult:
    value: object=None
    error: Exception|None=None
    cleanup_error: str|None=None

    def unwrap(self):
        if self.error is not None:raise self.error
        return self.value


def record_requests(jobs, semantic, provider_factory, execute_requests, progress):
    if execute_requests is not None and provider_factory is None:
        raise ValueError('Independent provider_factory is required for parallel records')

    def call(job):
        provider=None;result=CallResult()
        try:
            provider=provider_factory() if provider_factory else semantic
            result.value=provider.extract_records(job['context'],job['spec'],focus_page=job['focus'])
        except Exception as exc:result.error=exc
        finally:
            if provider_factory and provider is not None:
                try:
                    close=getattr(provider,'close',None)
                    if callable(close):close()
                except Exception as exc:result.cleanup_error=type(exc).__name__
        return result

    if execute_requests is not None:
        # Root-supplied helper owns start/completion progress on parent thread.
        # jobs carry the original event; provider threads must not call progress.
        return execute_requests(jobs,call)
    outcomes=[]
    for job in jobs:
        progress(**job['progress_event'])
        outcomes.append(call(job))
    return outcomes
