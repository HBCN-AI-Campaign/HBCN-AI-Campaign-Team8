import unittest

from app.parsing import normalize_native_bullets
from app.document_quality import assess_pages


class NativeBulletNormalizationTests(unittest.TestCase):
    def page(self, runs):
        class Page:
            def extract_text(self, visitor_text):
                for text, font in runs:
                    visitor_text(text, None, None, {'/BaseFont':font} if font else None, 10)
        return Page()

    def test_known_bullets_require_actual_font_and_preserve_body(self):
        text = '\uf09f 资本金与银行贷款配套使用\n\uf06c 发票累计金额小于/等于合同金额'
        result, receipts = normalize_native_bullets(self.page([(text, '/ABCDEF+Wingdings-Regular')]), text)
        self.assertEqual(result, text.replace('\uf09f','•').replace('\uf06c','•'))
        self.assertEqual([r['codepoint'] for r in receipts], ['U+F06C','U+F09F'])
        self.assertTrue(all(r['occurrences']==1 for r in receipts))
        report = assess_pages([dict(page=1,text=result,extraction=dict(method='native_pdf'))])
        self.assertEqual(report['units'][0]['retrieval_action'], 'include')

    def test_unproved_glyphs_remain_excluded_not_blanket_pua_bypass(self):
        for font in (None, '/ABCDEF+Arial', '/Wingdings2'):
            text='\uf06c正文'
            result, changes=normalize_native_bullets(self.page([(text,font)]),text)
            self.assertEqual((result,changes),(text,[]))
        text='\uf06c正文\ue123'
        result, changes=normalize_native_bullets(self.page([(text,'/Wingdings')]),text)
        self.assertEqual(result,'•正文\ue123')
        self.assertEqual(assess_pages([dict(page=1,text=result,extraction=dict(method='native_pdf'))])['units'][0]['retrieval_action'],'exclude')

    def test_mixed_fonts_or_incomplete_font_receipt_do_not_normalize(self):
        for runs in ([('\uf06c','/Wingdings'),('\uf06c','/Arial')], [('\uf06c','/Wingdings')]):
            self.assertEqual(normalize_native_bullets(self.page(runs),'\uf06c正文\uf06c'),('\uf06c正文\uf06c',[]))


if __name__=='__main__':
    unittest.main()
