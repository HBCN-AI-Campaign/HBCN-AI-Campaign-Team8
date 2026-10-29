"""Bounded offline regression checks using synthetic files and temporary receipts."""
from contextlib import nullcontext
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.models import Role
from app.parsing import jobs, task_submission
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError, validate_field_resolution
from app.parsing.normalization import normalize
from app.parsing.pipeline import ParsingPipeline, page_quality, resolve_parse_fields, validate_candidate, resolve
from app.parsing.preprocess import prepare
from app.parsing.registry import FIELDS
from tests import test_parsing_regional as regional_fixture
from tests import test_parsing_sdk_resolution as sdk_fixture


class SubtractionRoundTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.cfg=ParserSettings(_env_file=None,result_cache_enabled=False)

    def pdf(self, pages=2):
        import pypdfium2 as pdfium
        path=self.root/'synthetic.pdf'
        with pdfium.PdfDocument.new() as document:
            for _ in range(pages):
                document.new_page(100,100).close()
            document.save(path)
        return path

    def test_native_document_open_failure_still_renders_real_pdf(self):
        path=self.pdf()
        with patch('pdfplumber.open',side_effect=ValueError('synthetic text layer failure')):
            pages=prepare(path,self.cfg)
        self.assertEqual([p.number for p in pages],[1,2])
        for page in pages:
            self.assertTrue(page.image.startswith(b'\x89PNG'))
            self.assertTrue(page.needs_ocr)
            self.assertEqual(page.errors,['PDF_TEXT_EXTRACTION_FAILED'])
            self.assertEqual(page.blocks,[])

    def test_one_native_page_failure_keeps_other_native_text_and_images(self):
        path=self.pdf()
        broken=Mock(); broken.extract_words.side_effect=RuntimeError('synthetic')
        native=SimpleNamespace(width=100,height=100,images=[],extract_words=lambda:[{
            'text':'synthetic native text long enough to avoid OCR on this page',
            'x0':1,'x1':90,'top':10,'bottom':20}])
        with patch('pdfplumber.open',return_value=nullcontext(SimpleNamespace(pages=[broken,native]))):
            pages=prepare(path,self.cfg)
        self.assertTrue(pages[0].needs_ocr)
        self.assertFalse(pages[1].needs_ocr)
        self.assertEqual(pages[1].blocks[0].bbox,[.01,.1,.9,.2])
        self.assertEqual(pages[1].blocks[0].method,'pdf_text')
        self.assertTrue(all(p.image for p in pages))
        pages[0].blocks=[Block('ocr','synthetic',[.1,.1,.2,.2],1,'ocr')]
        self.assertEqual(page_quality(pages[0])['ocr_status'],'completed')

    def test_rendering_failure_and_real_page_limit_still_fail_truthfully(self):
        path=self.pdf()
        with self.assertRaisesRegex(ParseError,'PAGE_LIMIT'):
            prepare(path,ParserSettings(_env_file=None,max_pages=1))
        path.write_bytes(b'synthetic invalid PDF')
        with self.assertRaisesRegex(ParseError,'INVALID_OR_ENCRYPTED_PDF'):
            prepare(path,self.cfg)

    def test_regional_ocr_errors_do_not_skip_visual_or_claim_ocr_verification(self):
        for error in (ParseError('OCR_REQUEST_FAILED'),RuntimeError('private synthetic detail')):
            with self.subTest(error=type(error).__name__):
                pipeline,page,spec,candidates=regional_fixture.RegionalTests().choice_pipeline()
                old=deepcopy(candidates[spec['key']][0])
                pipeline.ocr.analyze.side_effect=error
                attempts=pipeline._retry_regions([page],'DRAWDOWN_INSTRUCTION',[spec],candidates)
                pipeline.semantic.extract.assert_called_once()
                self.assertIs(pipeline.semantic.extract.call_args.args[0][0],page)
                self.assertTrue(pipeline.semantic.extract.call_args.kwargs['visual'])
                self.assertEqual(attempts[0]['status'],'completed')
                self.assertIn('ocr_error',attempts[0])
                self.assertNotIn('private',json.dumps(attempts))
                self.assertEqual(candidates[spec['key']][0],old)
                self.assertEqual(candidates[spec['key']][-1]['verification'],'pixels_without_regional_ocr')

    def test_regional_visual_failure_keeps_ocr_failure_and_original_candidate(self):
        pipeline,page,spec,candidates=regional_fixture.RegionalTests().choice_pipeline()
        pipeline.ocr.analyze.side_effect=ParseError('OCR_REQUEST_FAILED')
        pipeline.semantic.extract.side_effect=ParseError('VISION_REQUEST_FAILED')
        attempts=pipeline._retry_regions([page],'DRAWDOWN_INSTRUCTION',[spec],candidates)
        self.assertEqual(attempts[0]['status'],'failed')
        self.assertEqual(attempts[0]['ocr_error'],'OCR_REQUEST_FAILED')
        self.assertEqual(attempts[0]['code'],'VISION_REQUEST_FAILED')
        self.assertEqual(len(candidates[spec['key']]),1)

    def uploads(self):
        uploads=[]
        for index in range(2):
            path=self.root/f'{index}.pdf'
            path.write_bytes(f'synthetic input {index}'.encode())
            uploads.append({'filename':f'file-{index}.pdf','path':str(path),'type_code':'PAYMENT_INSTRUCTION'})
        return uploads

    def parse_two(self,uploads,side_effect):
        pipeline=ParsingPipeline(self.cfg,ocr=Mock(),semantic=Mock(),business_runner=lambda *_:{'items':[]})
        with patch.object(pipeline,'parse_document',side_effect=side_effect) as parse:
            result=pipeline.parse(uploads)
        return result,parse

    @staticmethod
    def valid_doc():
        return dict(type_code='PAYMENT_INSTRUCTION',fields=[],issues=[],status='needs_review',page_count=1)

    def test_unexpected_file_error_preserves_type_digest_and_continues_next_file(self):
        uploads=self.uploads()
        result,parse=self.parse_two(uploads,[RuntimeError('private synthetic detail'),self.valid_doc()])
        first,second=result['documents']
        self.assertEqual(parse.call_count,2)
        self.assertEqual(first['type_code'],'PAYMENT_INSTRUCTION')
        self.assertEqual(first['source_sha256'],hashlib.sha256(Path(uploads[0]['path']).read_bytes()).hexdigest())
        self.assertEqual(first['parse_error']['code'],'DOCUMENT_PARSE_FAILED')
        self.assertEqual(first['parse_error']['exception_type'],'RuntimeError')
        self.assertNotIn('private',json.dumps(first))
        self.assertEqual(second['page_count'],1)

    def test_missing_file_does_not_fail_again_in_exception_handler(self):
        uploads=self.uploads(); Path(uploads[0]['path']).unlink()
        result,parse=self.parse_two(uploads,[self.valid_doc()])
        self.assertEqual(parse.call_count,1)
        self.assertIsNone(result['documents'][0]['source_sha256'])
        self.assertEqual(result['documents'][0]['parse_error']['exception_type'],'FileNotFoundError')
        self.assertEqual(result['documents'][1]['page_count'],1)

    def test_known_parse_error_keeps_selected_type_and_continues(self):
        result,parse=self.parse_two(self.uploads(),[ParseError('INVALID_IMAGE'),self.valid_doc()])
        self.assertEqual(parse.call_count,2)
        self.assertIn('INVALID_IMAGE',result['documents'][0]['issues'])
        self.assertEqual(result['documents'][0]['type_code'],'PAYMENT_INSTRUCTION')

    def test_missing_reference_context_does_not_block_sdk(self):
        runner=Mock(return_value={'items':[sdk_fixture.decision()]})
        with patch('app.parsing.source_context.field_source_context',side_effect=FileNotFoundError):
            result=resolve_parse_fields(sdk_fixture.receipt(),runner)
        runner.assert_called_once()
        self.assertEqual(runner.call_args.args[1]['field_source_context']['references'],[])
        self.assertEqual(result['documents'][0]['fields'][0]['value'],'9007199254740993.01')
        self.assertIn('FIELD_SOURCE_CONTEXT_UNAVAILABLE',[e['code'] for e in result['field_resolution']['errors']])

    def test_sdk_ambiguous_payment_dates_land_as_unverified_working_values(self):
        # Deliberately not the eighth-set benchmark date: no format guessing.
        ambiguous='04/05/2031'
        source={'documents':[{'doc_code':'PAY1','type_code':'PAYMENT_INSTRUCTION','page_count':1,'fields':[]}]}
        def runner(_,payload):
            return {'items':[{**sdk_fixture.decision('PAY1:'+key),'value':ambiguous,
                'verification_status':'verified'} for key in ('application_date','debit_date')]}
        result=resolve_parse_fields(source,runner)
        document=result['documents'][0]
        for key in ('application_date','debit_date'):
            field=next(f for f in document['fields'] if f['key']==key)
            self.assertEqual(field['value'],ambiguous)
            self.assertEqual(field['effective_value'],ambiguous)
            self.assertEqual(field['verification_status'],'needs_review')
            self.assertIn('月日顺序',field['reminder'])
            self.assertEqual(field['evidence_refs'][0]['page'],1)
            self.assertIsNone(field['source'])
            self.assertEqual(document['rule_fields'][key]['value'],ambiguous)
        self.assertNotIn('INVALID_AI_FIELD_DTO',[e['code'] for e in result['field_resolution']['errors']])
        with self.assertRaises(ValueError):
            normalize(ambiguous,'date')

    def test_sdk_iso_dates_keep_verification_and_null_dates_stay_null(self):
        spec={'data_type':'date'}
        for raw,expected in [('2032年11月23日','2032-11-23'),('2032-11-23','2032-11-23'),(None,None),('  ',None)]:
            with self.subTest(raw=raw):
                item={**sdk_fixture.decision(),'value':raw,'verification_status':'verified'}
                out=validate_field_resolution(item,spec,'PAY1')
                self.assertEqual(out['value'],expected)
                self.assertEqual(out['verification_status'],'verified')
        with self.assertRaisesRegex(ValueError,'INVALID_AI_FIELD_DATE_TYPE'):
            validate_field_resolution({**sdk_fixture.decision(),'value':{'day':23}},spec,'PAY1')

    def test_sdk_unconverted_date_preserves_list_reminders_and_rejects_wrong_doc(self):
        item={**sdk_fixture.decision(),'value':'date unclear','reminder':['original reminder']}
        out=validate_field_resolution(item,{'data_type':'date'},'PAY1')
        self.assertEqual(out['value'],'date unclear')
        self.assertEqual(out['verification_status'],'needs_review')
        self.assertEqual(out['reminder'][0],'original reminder')
        self.assertEqual(item['reminder'],['original reminder'])
        item['evidence_refs']=[{'doc_code':'OTHER','page':1}]
        with self.assertRaisesRegex(ValueError,'AI_FIELD_EVIDENCE_WRONG_DOCUMENT'):
            validate_field_resolution(item,{'data_type':'date'},'PAY1')

    def test_numeric_recovery_never_selects_first_number_or_drops_minus(self):
        spec=next(s for s in FIELDS['PAYMENT_INSTRUCTION'] if s['key']=='amount')
        for raw in ('Invoice 731904; Total CNY 847.25','Amount: -847.25','-847.25'):
            with self.subTest(raw=raw):
                page=Page(1,100,100,b'',[Block('b',raw,[.1,.1,.9,.2],1,'ocr')])
                candidate=validate_candidate({'key':'amount','value':None,'raw_value':raw,
                    'block_ids':['b'],'visual_state':'clear'},spec,[page],'vision')
                self.assertIsNone(candidate['normalized_value'])
                self.assertIsNone(resolve(spec,[candidate])['value'])
                self.assertEqual(candidate['raw_value'],raw)
        page=Page(1,100,100,b'',[Block('b','CNY 847.25',[.1,.1,.9,.2],1,'ocr')])
        candidate=validate_candidate({'key':'amount','value':None,'raw_value':'CNY 847.25',
            'block_ids':['b'],'visual_state':'clear'},spec,[page],'vision')
        self.assertEqual(candidate['normalized_value'],'847.25')

    def test_authoritative_query_failure_is_explicit_503_instead_of_empty_list(self):
        from app.execution import service
        path=self.root/('a'*32+'.json'); path.write_text('{broken',encoding='utf-8')
        with patch.object(service,'list_executions',side_effect=SQLAlchemyError('private query failure')), \
                self.assertLogs(jobs._LOG,'ERROR'):
            with self.assertRaises(HTTPException) as raised:
                task_submission.list_runs(SimpleNamespace(role=Role.OPERATOR,id=37),Mock())
        self.assertEqual(raised.exception.status_code,503)
        self.assertEqual(raised.exception.detail['code'],'EXECUTION_UNAVAILABLE')
        self.assertNotIn(str(path),json.dumps(raised.exception.detail))
        self.assertNotIn('private',json.dumps(raised.exception.detail))
        self.assertEqual(path.read_text(),'{broken')

    def test_unreadable_legacy_receipt_is_reported_by_migration_not_live_status(self):
        from app.parsing.migrate_receipts import migrate
        path=self.root/('b'*32+'.json'); path.write_text('{}')
        with patch.object(Path,'read_bytes',side_effect=PermissionError('private synthetic detail')):
            report=migrate(self.root)
        self.assertEqual(report['records'][0]['action'],'error')
        self.assertNotIn('private',json.dumps(report))
        self.assertEqual(path.read_text(),'{}')

    def test_legitimate_empty_list_and_other_owner_still_private(self):
        from app.execution import service
        db=Mock()
        user=SimpleNamespace(role=Role.OPERATOR,id=37)
        with patch.object(service,'list_executions',return_value=[]) as listing, \
                patch.object(jobs,'data_dir',side_effect=AssertionError('No live JSON scan')):
            self.assertEqual(task_submission.list_runs(user,db),[])
            path=self.root/('c'*32+'.json'); path.write_text(json.dumps({'owner_id':38}))
            self.assertEqual(task_submission.list_runs(user,db),[])
        self.assertEqual(listing.call_args.kwargs,{'owner_id':37})


if __name__=='__main__':
    unittest.main()
