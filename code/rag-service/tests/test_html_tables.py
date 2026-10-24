"""Native HTML cell boundaries; no OCR, model or business-quality claims."""
import unittest
from unittest.mock import patch

from app.document_quality import assess_pages
from app.parsing import extract_pages


class HtmlTableTests(unittest.TestCase):
    def parse(self, text):
        with patch('app.parsing.OCRClient') as ocr:
            pages = extract_pages('synthetic.html', text.encode('utf-8'))
            ocr.assert_not_called()
        return pages

    def test_bilingual_currency_amount_empty_cells_and_tail_exception(self):
        pages = self.parse('<p>表前</p><table><tr><th>币种 Currency</th><th>金额 Amount</th><th>例外</th></tr>'
            '<tr><td>USD</td><td><b>5,000.00</b></td><td></td></tr>'
            '<tr><td>EUR</td><td></td><td>不得推定为 500</td></tr></table><p>表后不自动改金额。</p>')
        rows = [line for line in pages[0]['text'].splitlines() if '\t' in line]
        self.assertEqual(rows, ['币种 Currency\t金额 Amount\t例外','USD\t5,000.00\t','EUR\t\t不得推定为 500'])
        self.assertNotIn('USD5,000', pages[0]['text'])
        self.assertLess(pages[0]['text'].index('表前'), pages[0]['text'].index('USD'))
        self.assertLess(pages[0]['text'].index('EUR'), pages[0]['text'].index('表后'))
        self.assertEqual(assess_pages(pages)['status'], 'mechanically_checked')
        self.assertIsNone(pages[0]['page'])

    def test_omitted_cell_closers_entities_and_numeric_cells_keep_boundaries(self):
        pages = self.parse('<table><tr><th>币种<th>金额<tr><td>USD<td>5000<tr><td>EUR<td>500</table>'
            '<p>不满足 A &amp; B 时不得支付。</p>')
        self.assertIn('币种\t金额', pages[0]['text'])
        self.assertIn('USD\t5000', pages[0]['text'])
        self.assertIn('EUR\t500', pages[0]['text'])
        self.assertIn('A & B', pages[0]['text'])
        numbers = self.parse('<table><tr><td>50</td><td>00</td></tr></table>')[0]['text']
        self.assertIn('50\t00', numbers)
        self.assertNotIn('5000', numbers)

    def test_complex_tables_require_source_comparison_without_inventing_grid(self):
        for table in ('<table><tr><td colspan="2">USD 5000</td></tr></table>',
                      '<table><tr><td rowspan="2">USD</td><td>5000</td></tr></table>',
                      '<table><tr><td>Outer<table><tr><td>Inner 5000</td></tr></table></td></tr></table>'):
            with self.subTest(table=table):
                pages = self.parse(table)
                report = assess_pages(pages)
                self.assertEqual(report['status'], 'quality_review')
                self.assertIn('html_complex_table_structure', report['review_reasons'])
                self.assertEqual(pages[0]['text'].count('5000'), 1)
        plain = self.parse('<table><tr><td colspan="1" rowspan="1">USD</td><td>5000</td></tr></table>')
        self.assertEqual(assess_pages(plain)['status'], 'mechanically_checked')

    def test_scripts_styles_and_noscript_do_not_add_cells_or_review_flags(self):
        pages = self.parse('<style>.secret {color:red}</style><script>"<table><td colspan=2>BAD</table>"</script>'
            '<noscript><table><tr><td colspan="2">BAD</td></tr></table></noscript>'
            '<table><tr><td>USD</td><td>5000</td></tr></table>')
        self.assertNotIn('BAD', pages[0]['text'])
        self.assertNotIn('secret', pages[0]['text'])
        self.assertIn('USD\t5000', pages[0]['text'])
        self.assertEqual(assess_pages(pages)['status'], 'mechanically_checked')
