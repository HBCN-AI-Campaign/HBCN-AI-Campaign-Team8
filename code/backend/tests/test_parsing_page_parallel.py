"""Independent page providers retain stable source order and retry semantics."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.parsing.config import ParserSettings
from app.parsing.contracts import ParseError
from app.parsing.pipeline import ParsingPipeline


class PageParallelTests(unittest.TestCase):
    def pipeline(self,events):
        pipeline=ParsingPipeline(ParserSettings(),ocr=object(),semantic=object(),
                                 progress=lambda **event:events.append((threading.get_ident(),event)))
        pipeline._parallel_semantic=True
        return pipeline

    def test_out_of_order_workers_use_independent_providers_and_parent_callbacks(self):
        events=[];instances=[];closed=[];finished=[];parent=threading.get_ident()
        pipeline=self.pipeline(events)
        started=threading.Barrier(3)
        completed={number:threading.Event() for number in (1,2,3)}
        testcase=self
        class Model:
            def __init__(self):instances.append(self)
            def extract(self,pages,*args,**kwargs):
                number=pages[0].number
                # Require all three calls to overlap, then finish in reverse
                # order without relying on scheduler timing or machine load.
                started.wait(timeout=10)
                if number<3:
                    testcase.assertTrue(completed[number+1].wait(timeout=10))
                finished.append(number)
                completed[number].set()
                return [number]
            def close(self):closed.append(self)
        chunks=[[SimpleNamespace(number=n)] for n in (1,2,3)]
        with patch.object(pipeline,'_provider_factory',side_effect=Model):
            values=list(pipeline._candidate_batches(chunks,'PAYMENT_INSTRUCTION',[],visual=False,filename='real.pdf',total_pages=3))
        self.assertEqual([1,2,3],[v['raw'][0] for _,v in values])
        self.assertEqual([3,2,1],finished)
        self.assertEqual(3,len({id(p) for p in instances}))
        self.assertCountEqual(instances,closed)
        self.assertTrue(all(owner==parent for owner,_ in events))
        self.assertEqual(3,events[-1][1]['completed_chunks'])

    def test_truncation_retries_precede_later_results_without_losing_source_pages(self):
        events=[];pipeline=self.pipeline(events)
        class Model:
            def extract(self,pages,*args,**kwargs):
                if len(pages)>1 and pages[0].number==1:raise ParseError('SEMANTIC_OUTPUT_TRUNCATED')
                return [p.number for p in pages]
            def close(self):pass
        chunks=[[SimpleNamespace(number=n) for n in numbers] for numbers in ((1,2),(3,4))]
        with patch.object(pipeline,'_provider_factory',side_effect=Model):
            values=list(pipeline._candidate_batches(chunks,'PAYMENT_INSTRUCTION',[],visual=False,filename='real.pdf',total_pages=4))
        self.assertEqual([[1],[2],[3,4]],[v['raw'] for _,v in values])
        retry=next(t for t in pipeline._page_timings if t['stage']=='mapping_retry')
        self.assertFalse(retry['context_complete'])
        self.assertEqual([[1],[2]],retry['retry_pages'])

    def test_provider_cleanup_failure_does_not_erase_success(self):
        events=[];pipeline=self.pipeline(events)
        class Model:
            last_usage={'total_tokens':7}
            def extract(self,*args,**kwargs):return ['actual result']
            def close(self):raise OSError('isolated cleanup failure')
        with patch.object(pipeline,'_provider_factory',side_effect=Model):
            values=list(pipeline._candidate_batches([[SimpleNamespace(number=1)]],
                'PAYMENT_INSTRUCTION',[],visual=True,filename='real.pdf',total_pages=1))
        self.assertEqual(['actual result'],values[0][1]['raw'])
        receipt=pipeline._page_timings[0]['groups'][0]
        self.assertEqual('OSError',receipt['cleanup_error'])
        self.assertEqual({'total_tokens':7},receipt['usage'])


if __name__=='__main__':unittest.main()
