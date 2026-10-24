import io
import json
import unittest
import zipfile
from unittest.mock import Mock, patch

from docx import Document
from openpyxl import Workbook
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, create_string_object

from app.answer_graph import build_answer_graph
from app.document_quality import assess_pages
from app.evidence_context import evidence_source, runtime_payload
from app.parsing import extract_pages
from app.source_coverage import (NOTICE, VERSION, coverage_for_pages, coverage_warnings,
                                 display_target, inspect_references, source_scope)
from pdf_fixtures import page


def reference_pdf():
    writer = PdfWriter()
    value = page(writer, 'SYNTHETIC USD 5000 must not change. Annex A is a separate attachment.')
    writer.add_attachment('../../same.txt', b'UNREAD-ATTACHMENT USD 9999')
    writer.add_attachment('../../same.txt', b'UNREAD-DUPLICATE USD 8888')
    value[NameObject('/Annots')] = ArrayObject([writer._add_object(DictionaryObject({
        NameObject('/Subtype'): NameObject('/Link'), NameObject('/Rect'): ArrayObject(),
        NameObject('/A'): DictionaryObject({NameObject('/S'):NameObject('/URI'),
           NameObject('/URI'):create_string_object('https://user:SECRET@example.com/annex.pdf?token=SECRET#SECRET')})}))])
    output=io.BytesIO(); writer.write(output)
    return output.getvalue()


def candidate(summary):
    return {'document_id':'synthetic-doc','chunk_id':'chunk','document_keyword':'synthetic.pdf',
            'content':'SYNTHETIC USD 5000 must not change. Annex A is a separate attachment.',
            'metadata':{'scope':'project_design','source_coverage':summary}, 'similarity':None}


class SourceCoverageTests(unittest.TestCase):
    def test_office_relation_byte_budget_is_checked_before_decompression(self):
        value=io.BytesIO()
        with zipfile.ZipFile(value,'w',zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('_rels/.rels',b'x'*101)
        with patch.object(zipfile.ZipFile,'read',side_effect=AssertionError('oversized relation must not be read')):
            pages=[{'page':1,'text':'SYNTHETIC USD 5000'}]
            manifest=inspect_references('limited.docx',value.getvalue(),pages,max_relation_bytes=100)
        self.assertEqual(manifest['inspection'],'partial')
        self.assertEqual(manifest['entries'],[])

    def test_pdf_duplicate_names_are_only_registered_and_embedded_bytes_never_read(self):
        from pypdf.generic._files import EmbeddedFile
        with patch.object(EmbeddedFile,'content',new_callable=__import__('unittest.mock',fromlist=['PropertyMock']).PropertyMock,
                          side_effect=AssertionError('embedded payload must not be accessed')):
            pages=extract_pages('references.pdf',reference_pdf())
        manifest=pages[0]['extraction']['source_references']
        summary=coverage_for_pages(pages)
        self.assertEqual(summary['observed'],{'embedded_file':2,'link':1,'text_mention':2,'unexpanded_object':0})
        self.assertEqual([x['label'] for x in manifest['entries'] if x['kind']=='embedded_file'],['../../same.txt']*2)
        self.assertNotIn('SECRET',str(manifest))
        self.assertNotIn('UNREAD-ATTACHMENT',str(pages))
        self.assertEqual(assess_pages(pages)['status'],'mechanically_checked')
        self.assertFalse(manifest['targets_fetched']); self.assertFalse(manifest['embedded_bodies_read'])
        self.assertIn('USD 5000',pages[0]['text'])

    def test_html_and_office_links_stay_text_hints_without_network_or_payload_extraction(self):
        html=extract_pages('a.html',b'<p>Amount USD 5000.</p><a href="https://a.example/annex?key=SECRET">Annex A</a><a href="javascript:SECRET">extra</a>')
        self.assertEqual(coverage_for_pages(html)['observed']['link'],2)
        self.assertNotIn('SECRET',str(html[0]['extraction']['source_references']))
        book=Workbook(); book.active['A1']='Amount USD 5000'; book.active['A1'].hyperlink='https://a.example/attachment?key=SECRET'
        buffer=io.BytesIO(); book.save(buffer); book.close()
        self.assertEqual(coverage_for_pages(extract_pages('a.xlsx',buffer.getvalue()))['observed']['link'],1)
        document=Document(); document.add_paragraph('附件A / USD 5000')
        buffer=io.BytesIO(); document.save(buffer)
        output=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as source, zipfile.ZipFile(output,'w') as target:
            for item in source.infolist(): target.writestr(item,source.read(item))
            target.writestr('word/embeddings/embedded.bin',b'UNREAD-OBJECT')
        pages=extract_pages('a.docx',output.getvalue())
        self.assertEqual(coverage_for_pages(pages)['observed']['embedded_file'],1)
        self.assertNotIn('UNREAD-OBJECT',str(pages))

    def test_mention_does_not_assert_missing_body_and_changes_bind_exact_report(self):
        pages=extract_pages('body.txt','正文金额USD 5000。\n附录A：本页已给出条款，不是独立文件。'.encode())
        before=assess_pages(pages)
        self.assertEqual(coverage_for_pages(pages)['observed']['text_mention'],1)
        self.assertNotIn('missing',str(coverage_for_pages(pages)))
        pages[0]['extraction']['source_references']['entries'][0]['label']='changed'
        after=assess_pages(pages)
        self.assertNotEqual(before['parsed_sha256'],after['parsed_sha256'])
        self.assertNotEqual(before['report_sha256'],after['report_sha256'])
        self.assertIn('USD 5000',pages[0]['text'])

    def test_limits_errors_and_old_records_do_not_claim_complete_attachments(self):
        text='\n'.join('附件'+str(i) for i in range(8))
        pages=[{'page':1,'text':text,'extraction':{'method':'native_pdf'}}]
        manifest=inspect_references('a.txt',text.encode(),pages,max_entries=2)
        self.assertEqual(len(manifest['entries']),2); self.assertEqual(manifest['inspection'],'partial')
        summary=coverage_for_pages(pages)
        self.assertTrue(any('未完成' in x for x in coverage_warnings([candidate(summary)])))
        bad=Mock(); bad.attachment_list=iter([]); bad.pages=[{'/Annots':[None]}]
        self.assertEqual(inspect_references('bad.pdf',b'',pages,pdf_reader=bad)['inspection'],'partial')
        self.assertEqual(coverage_for_pages([{'text':'old'}])['inspection'],'not_recorded')
        self.assertEqual(source_scope([candidate({'version':VERSION,'inspection':'observed','observed':'bad'})])[0]['observed'],{})

    def test_url_hints_remove_userinfo_query_fragments_and_never_turn_relative_or_active_targets_into_urls(self):
        self.assertEqual(display_target('https://user:SECRET@a.example:443/annex?token=SECRET#SECRET'),'https://a.example:443/annex')
        for value in ('javascript:alert(1)','file:///secret','../annex.pdf','https://[malformed','https://a.example:bad'):
            self.assertNotIn('secret',display_target(value)); self.assertNotIn('alert',display_target(value))

    def test_runtime_scope_survives_long_document_name_and_does_not_send_inventory_labels(self):
        item=candidate(coverage_for_pages(extract_pages('a.pdf',reference_pdf())))
        item['document_keyword']='X'*1000
        source=evidence_source(item)
        self.assertTrue(source.startswith('附件/外链/提及仅登记'))
        self.assertNotIn('../../same',source)
        payload=runtime_payload(message='body?',instructions='reference',evidence=[item])
        self.assertEqual(payload['evidence'][0]['text'],item['content'])
        self.assertIn('未展开正文',payload['evidence'][0]['source'])

    def test_graph_keeps_body_usable_with_explicit_scope_but_missing_attachment_body_stays_insufficient(self):
        summary=coverage_for_pages(extract_pages('a.pdf',reference_pdf()))
        for sufficient in (True,False):
            engine,runtime=Mock(),Mock();engine.retrieve.return_value=[candidate(summary)]
            runtime.complete.side_effect=[json.dumps({'intent':'rule','queries':[]}),json.dumps({
                'relevant':True,'sufficient':sufficient,'selected':[1], 'rewrite':'',
                'missing':[] if sufficient else ['附件A正文未提供，不能确认其金额要求']})]
            result=build_answer_graph(engine,runtime,generate_answer=False).invoke({
                'query':'正文金额是什么' if sufficient else '附件A具体要求是什么','scope':'project_design','top_k':5})['result']
            self.assertEqual(result['evidence_status'],'sufficient' if sufficient else 'insufficient')
            self.assertIn(NOTICE,result['warnings'])
            self.assertEqual(result['context_coverage']['source_documents'][0]['observed']['embedded_file'],2)
            self.assertIn('需要附件具体条款',runtime.complete.call_args.kwargs['instructions'])
            self.assertNotIn('answer',result)

    def test_other_source_types_are_not_mislabelled_as_inspected_local_containers(self):
        for kind in ('pkulaw','web_context'):
            item=candidate({}); item['metadata']['source_type']=kind
            self.assertEqual(source_scope([item]),[])
            self.assertEqual(coverage_warnings([item]),[])
