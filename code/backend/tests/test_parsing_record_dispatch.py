"""Offline contracts for independent provider calls and bounded record groups."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import get_ident
import unittest

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.request_dispatch import record_requests
from app.parsing.structured import extract_structures
from app.parsing.terms import clause_scopes, extract_terms, literal_row


def page(number, texts):
    return Page(number, 1000, 1000, b'offline-image', [
        Block(f'p{number}b{i}', text, [.1, .1+i*.03, .8, .12+i*.03], .99, 'native')
        for i, text in enumerate(texts)])


def schedules(count=7):
    return [page(n, ['SCHEDULE OF FACILITIES', f'Facility {n}', 'Purpose', f'Use {n}',
                     *(['GENERAL TERMS AND CONDITIONS FOR FACILITIES'] if n==count else [])])
            for n in range(1, count+1)]


def execute_with_parent_progress(progress):
    def execute(jobs, work):
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures=[]
            for job in jobs:
                progress(**job['progress_event'])
                futures.append(pool.submit(work, job))
            return [future.result() for future in futures]
    return execute


class RecordDispatchTests(unittest.TestCase):
    def test_independent_provider_per_call_closes_and_parent_reports_progress(self):
        created=[];worker_threads=[];progress_threads=[]
        class Provider:
            def __init__(self):
                created.append(self);self.closed=0
            def extract_records(self, context, spec, *, focus_page):
                worker_threads.append(get_ident())
                return {'records': [], 'complete': True, 'focus': focus_page}
            def close(self):self.closed+=1
        jobs=[dict(context=[], spec={}, focus=n, progress_event=dict(stage='structure', page=n))
              for n in range(5)]
        def progress(**event):progress_threads.append(get_ident())
        results=record_requests(jobs, None, Provider, execute_with_parent_progress(progress), progress)
        self.assertEqual([r.unwrap()['focus'] for r in results], list(range(5)))
        self.assertEqual(len({id(provider) for provider in created}), 5)
        self.assertTrue(all(provider.closed == 1 for provider in created))
        self.assertEqual(progress_threads, [get_ident()]*5)
        self.assertTrue(all(thread != get_ident() for thread in worker_threads))

    def test_provider_failure_keeps_original_error_when_close_also_fails(self):
        class Provider:
            def extract_records(self, *args, **kwargs):raise ParseError('RECORD_FAILURE')
            def close(self):raise RuntimeError('private cleanup detail')
        outcome=record_requests([dict(context=[], spec={}, focus=1, progress_event={})],
                                None, Provider, None, lambda **event: None)[0]
        self.assertEqual(outcome.cleanup_error, 'RuntimeError')
        with self.assertRaisesRegex(ParseError, 'RECORD_FAILURE'):outcome.unwrap()

    def test_parallel_shared_provider_is_rejected_before_any_call(self):
        calls=[]
        with self.assertRaisesRegex(ValueError, 'provider_factory'):
            record_requests([], object(), None, lambda jobs, fn: calls.append('called'), lambda **event: None)
        self.assertEqual(calls, [])

    def test_structure_preserves_round_robin_budget_and_cleanup_diagnostics(self):
        seen=[]
        class Provider:
            def extract_records(self, context, spec, *, focus_page):
                seen.append((spec['key'], focus_page, [p.number for p in context]))
                return {'records': [], 'complete': True}
            def close(self):raise RuntimeError('private cleanup detail')
        pages=[page(n, ['ordinary text']) for n in range(1, 5)]
        progress=lambda **event: None
        fields, attempts=extract_structures(pages, None, ParserSettings(_env_file=None,
            max_structure_calls=5, max_vision_pages_per_call=2), progress,
            execute_requests=execute_with_parent_progress(progress), provider_factory=Provider)
        expected=[('borrowers', 1), ('facility_limits', 1), ('borrower_allocations', 1),
                  ('borrowers', 2), ('facility_limits', 2)]
        self.assertEqual([(a['key'], a['focus_page']) for a in attempts], expected)
        self.assertEqual(Counter((key, focus) for key, focus, _ in seen), Counter(expected))
        self.assertTrue(all(len(context) == 2 for _, _, context in seen))
        self.assertTrue(all(a['status'] == 'completed' and a['cleanup_error'] == 'RuntimeError' for a in attempts))
        self.assertEqual(next(f for f in fields if f['key']=='borrower_allocations')['unvisited_pages'], [2, 3, 4])

    def test_terms_preserve_earlier_format_retry_before_later_initial_budget(self):
        pages=schedules();clauses=clause_scopes(pages)[0]
        for budget in range(9):
            seen=[]
            class Provider:
                def extract_records(self, context, spec, *, focus_page):
                    seen.append((focus_page, bool(spec.get('format_repair'))))
                    records=[literal_row(c) for c in clauses if c.focus==focus_page]
                    if focus_page%2 and not spec.get('format_repair'):
                        records[0]['facility_name']={'raw_value':f'Facility {focus_page}'}
                    return dict(records=records, complete=True)
                def close(self):pass
            progress=lambda **event: None
            field, attempts=extract_terms(pages, None, ParserSettings(_env_file=None,
                max_terms_calls=budget), progress,
                execute_requests=execute_with_parent_progress(progress), provider_factory=Provider)
            priority=[(focus, retry) for focus in range(1, 8)
                      for retry in ((False, True) if focus%2 else (False,))][:budget]
            self.assertEqual([(a['focus_page'], a['format_retry']) for a in attempts], priority)
            self.assertEqual(Counter(seen), Counter(priority))
            self.assertLessEqual(len(attempts), budget)

    def test_terms_close_failure_keeps_valid_scoped_result_and_attempt_diagnostic(self):
        pages=schedules(3);clauses=clause_scopes(pages)[0]
        class Provider:
            def extract_records(self, context, spec, *, focus_page):
                return dict(records=[literal_row(c) for c in clauses if c.focus==focus_page], complete=True)
            def close(self):raise RuntimeError('private cleanup detail')
        progress=lambda **event: None
        field, attempts=extract_terms(pages, None, ParserSettings(_env_file=None), progress,
            execute_requests=execute_with_parent_progress(progress), provider_factory=Provider)
        self.assertEqual(field['status'], 'accepted')
        self.assertEqual(len(field['value']), 3)
        self.assertTrue(all(a['status']=='completed' and a['cleanup_error']=='RuntimeError' for a in attempts))

    def test_terms_incomplete_fallback_uses_same_total_budget_without_format_retry(self):
        pages=schedules(2);clauses=clause_scopes(pages)[0]
        seen=[]
        class Provider:
            def extract_records(self, context, spec, *, focus_page):
                seen.append((focus_page, spec.get('scope')))
                return dict(records=[literal_row(c) for c in clauses if c.focus==focus_page], complete=False)
            def close(self):pass
        progress=lambda **event: None
        field, attempts=extract_terms(pages, None, ParserSettings(_env_file=None,
            max_terms_calls=3), progress, execute_requests=execute_with_parent_progress(progress),
            provider_factory=Provider)
        self.assertEqual(len(seen), 3)
        self.assertEqual([(a['focus_page'], a.get('scope')) for a in attempts],
                         [(1, None), (2, None), (1, 'image_fallback')])
        self.assertFalse(any(a['format_retry'] for a in attempts))
        self.assertIsNone(field['value'])
        self.assertIn('TERMS_PAGE_INCOMPLETE', field['issues'])


if __name__=='__main__':unittest.main()
