"""Keep unselected OCR source text for later task reading without another OCR."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.parsing.cache import ResultCache
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page
from app.parsing.pipeline import ParsingPipeline


class FullSourceReceiptTests(unittest.TestCase):
    def test_complete_original_ocr_text_survives_field_selection_and_result_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder) / 'isolated.pdf'
            original.write_bytes(b'isolated source identity')
            pages = [Page(1, 100, 100, b'pixels'),
                     Page(2, 100, 100, b'pixels', needs_ocr=False,
                          blocks=[Block('p2b0', 'Native page exact text', [.1, .1, .9, .9], 1, 'native')])]
            ocr = Mock()
            ocr.analyze_pages = Mock(return_value={1: [
                Block('p1b0', 'Referenced amount 10.00', [.1, .1, .9, .2], .9, 'textin'),
                Block('p1b1', 'Unselected limiting clause — exact source', [.1, .3, .9, .5], .8, 'textin')]})
            pipeline = ParsingPipeline(ParserSettings(_env_file=None), ocr=ocr, semantic=object())
            # No candidate is selected. The saved source still must contain all
            # original OCR blocks, not just whichever fields the model cited.
            with patch('app.parsing.pipeline.prepare', return_value=pages), \
                 patch.object(pipeline, '_candidate_batches', return_value=[]), \
                 patch.object(pipeline, '_retry_regions', return_value=[]), \
                 patch.object(pipeline, '_correct_from_pixels', return_value=[]):
                receipt = pipeline.parse_document(original, 'isolated.pdf', 'uploads/isolated.pdf',
                                                  type_code='DRAWDOWN_INSTRUCTION')
            self.assertEqual(ocr.analyze_pages.call_count, 1)
            self.assertEqual(receipt['ocr_text_pages'][0]['text'],
                'Referenced amount 10.00\nUnselected limiting clause — exact source')
            self.assertEqual(receipt['ocr_text_pages'][1]['page'], 2)
            self.assertEqual(receipt['ocr_text_pages'][1]['text'], 'Native page exact text')
            cache = ResultCache(root_dir=Path(folder) / 'cache')
            cache.store('digest', 'textin', 'visual', 'schema', receipt)
            reused = cache.reused(cache.load('digest', 'textin', 'visual', 'schema'), 'same.pdf', 'uploads/same.pdf')
            self.assertEqual(reused['ocr_text_pages'], receipt['ocr_text_pages'])


if __name__ == '__main__':
    unittest.main()
