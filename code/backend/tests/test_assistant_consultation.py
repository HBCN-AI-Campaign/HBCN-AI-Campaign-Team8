"""Offline source reading only: temporary PDFs and persisted OCR-shaped receipts.

No database connections, HTTP clients, OCR/model calls or running services.
"""
import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.assistant_consultation import MARKER, consultation_request, selected_evidence
from app.assistant_evidence import cited_sources, prepare_evidence
from app.assistant_service import _rag_search, run_agent_events, task_context
from app.assistant_readiness import ASSISTANT_PROTOCOL


def pdf_bytes(texts):
    """Small real text PDF built locally, independent of a PDF creation service."""
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'']
    objects.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    page_ids = []
    for text in texts:
        page_id = len(objects) + 1
        page_ids.append(page_id)
        stream = f'BT /F1 12 Tf 30 750 Td ({text}) Tj ET'.encode('ascii')
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 3 0 R >> >> /Contents {page_id + 1} 0 R >>'.encode())
        objects.append(b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream')
    objects[1] = f'<< /Type /Pages /Count {len(page_ids)} /Kids ['.encode() + b' '.join(f'{number} 0 R'.encode() for number in page_ids) + b'] >>'
    data, offsets = b'%PDF-1.4\n', [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(data)
    data += f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode()
    data += b''.join(f'{offset:010} 00000 n \n'.encode() for offset in offsets[1:])
    return data + f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF'.encode()


def message(*references, question='Explain my selected material'):
    return question + MARKER + json.dumps({'version': 1, 'userText': question,
                                          'references': references}, ensure_ascii=False)


class ConsultationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.patch = patch('app.config.UPLOAD_DIR', self.root)
        self.patch.start()
        (self.root / 'batch').mkdir()

    def tearDown(self):
        self.patch.stop()
        self.directory.cleanup()

    def document(self, texts, fields=None):
        data = pdf_bytes(texts)
        (self.root / 'batch' / 'real.pdf').write_bytes(data)
        return {'document_id': '17', 'doc_code': 'REAL-DOC', 'pdf_file': 'uploads/batch/real.pdf',
                'fields': fields or {}}, data

    def test_selected_document_reads_real_page_and_ignores_client_quote_and_path(self):
        doc, _ = self.document(['First page fact', 'Real payment clause'])
        raw = message({'key': 'document:17:all', 'docId': '17', 'page': 2,
                       'text': 'Invented client quote', 'pdf_file': '/private/elsewhere.pdf'})
        evidence, notices = selected_evidence({'documents': [doc]}, raw)
        self.assertFalse(notices)
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]['page'], 2)
        self.assertIn('Real payment clause', evidence[0]['text'])
        self.assertNotIn('Invented', json.dumps(evidence))
        self.assertNotIn('bbox', evidence[0])
        prepared = prepare_evidence(evidence, [])
        citations, valid = cited_sources('Fact [E1]', prepared, tool_used=True)
        self.assertTrue(valid)
        self.assertEqual(citations[0]['pdf_file'], doc['pdf_file'])
        self.assertEqual(citations[0]['doc_code'], 'REAL-DOC')
        self.assertEqual(citations[0]['page'], 2)

    def test_foreign_docid_and_user_selection_never_become_original_evidence(self):
        doc, _ = self.document(['Real fact'])
        raw = message({'key': 'document:999:all', 'docId': '999', 'text': 'Fake fact'},
                      {'key': 'selection:some words', 'text': 'User added background'})
        with patch('app.business_review.adapter.document_path') as read:
            evidence, notices = selected_evidence({'documents': [doc]}, raw)
        read.assert_not_called()
        self.assertEqual(evidence, [])
        self.assertTrue(notices)

    def test_scanned_original_uses_bound_literal_ocr_not_model_transcription(self):
        doc, data = self.document([''])
        def block(identity, text, **extra):
            return {'block_id': identity, 'page': 1, 'bbox': [.1, .1, .6, .2],
                    'text': text, 'method': 'textin_sdk', **extra}
        doc['fields'] = {'amount': 'Normalized working amount', '_parsing': {
            'source_sha256': hashlib.sha256(data).hexdigest(), 'fields': {'amount': {'machine': {
                'candidates': [{'evidence': [block('p1b0', 'Actual cached OCR amount'),
                                            block('p1b1', 'Model guess', text_origin='model_transcription'),
                                            block('p99b0', 'Out of range', page=99)]}],
            }}}}}
        evidence, _ = selected_evidence({'documents': [doc]}, message({'docId': '17', 'key': 'document:17:amount'}))
        self.assertEqual(len(evidence), 1)
        self.assertIn('Actual cached OCR amount', evidence[0]['text'])
        self.assertNotIn('Model guess', evidence[0]['text'])
        self.assertNotIn('Normalized working amount', evidence[0]['text'])
        self.assertNotIn('Out of range', evidence[0]['text'])
        self.assertNotIn('bbox', evidence[0])

    def test_changed_original_does_not_reuse_old_ocr_as_this_file_quote(self):
        doc, _ = self.document([''])
        doc['fields'] = {'_parsing': {'source_sha256': 'old-hash', 'fields': {'value': {'machine': {
            'candidates': [{'evidence': [{'block_id': 'p1b0', 'page': 1, 'text': 'Old source', 'method': 'textin_sdk'}]}],
        }}}}}
        evidence, notices = selected_evidence({'documents': [doc]}, message({'docId': '17'}))
        self.assertEqual(evidence, [])
        self.assertTrue(notices)

    def test_original_quote_is_prioritized_without_uploaded_chat_attachment(self):
        doc, _ = self.document(['Read without uploading again'])
        warnings = []
        with patch('app.assistant_service.settings.RAG_BASE_URL', ''), patch(
                'app.assistant_service.settings.RAG_SERVICE_TOKEN', ''):
            hits = _rag_search({'documents': [doc], 'results': []}, message({'docId': '17'}), warnings)
        self.assertIn('Read without uploading again', hits[0]['text'])
        self.assertEqual(hits[0]['pdf_file'], doc['pdf_file'])

    def test_selected_comparison_uses_current_server_result_not_card_text(self):
        raw = message({'key': 'finding:rule-2', 'text': 'Client says passed'})
        evidence, _ = selected_evidence({'results': [{'finding_id': 'rule-2', 'rule_id': 'R2',
                                                     'status': 'fail', 'why': 'Server finding'}]}, raw)
        self.assertIn('Server finding', evidence[0]['text'])
        self.assertNotIn('Client says passed', evidence[0]['text'])

    def test_current_comparison_keeps_stored_ai_risk_and_reminder_without_reassessment(self):
        finding = {'finding_id': 'R2', 'rule_id': 'R2', 'why': 'Stored comparison', 'reason': 'Stored AI reason',
                   'risk_level': 'high', 'risk_reason': 'Stored risk rationale', 'reminder': ['Check original date'],
                   'related_fields': [{'doc_id': 17, 'field_key': 'amount'}]}
        task = SimpleNamespace(id=1, task_code='TEST', documents=[], results=[], borrower='Borrower',
                               drawdown_currency='USD', drawdown_amount=None, status='pending')
        with patch('app.business_review.service.latest_review_run', return_value=None), patch(
                'app.business_review.service.run_response', return_value={'is_current': True,
                    'status': 'needs_review', 'findings': [finding]}):
            context = task_context(task, object())
        stored = context['results'][0]
        for key in ('reason', 'risk_level', 'risk_reason', 'reminder', 'related_fields'):
            self.assertEqual(stored[key], finding[key])

    def test_comparison_uses_saved_source_to_read_original_again_not_a_model_quote(self):
        doc, _ = self.document(['First unrelated page', 'Source for comparison'])
        raw = message({'key': 'finding:R2', 'text': 'Client comparison summary'})
        evidence, notices = selected_evidence({'documents': [doc], 'results': [{'rule_id': 'R2',
            'evidence_refs': [{'doc_code': 'REAL-DOC', 'page': 2, 'text': 'Old model quote'}]}]}, raw)
        self.assertFalse(notices)
        original = next(item for item in evidence if item['type'] == 'document')
        self.assertIn('Source for comparison', original['text'])
        self.assertNotIn('Old model quote', original['text'])

    def test_comparison_docid_field_reference_uses_authorized_document_source_page(self):
        doc, _ = self.document(['Other field', 'Actual field source'])
        doc['fields'] = {'amount': 'Current amount'}
        doc['field_sources'] = {'amount': {'page': 2}}
        evidence, notices = selected_evidence({'documents': [doc], 'results': [{'rule_id': 'R2',
            'related_fields': [{'doc_id': 17, 'field_key': 'amount', 'quote': 'Not trusted quote', 'page': 1},
                               {'doc_id': 99, 'field_key': 'amount'}]}]}, message({'key': 'finding:R2'}))
        self.assertFalse(notices)
        originals = [item for item in evidence if item['type'] == 'document']
        self.assertEqual(len(originals), 1)
        self.assertEqual(originals[0]['page'], 2)
        self.assertIn('Actual field source', originals[0]['text'])
        self.assertNotIn('Not trusted quote', originals[0]['text'])

    def test_missing_original_is_an_honest_gap_without_client_quote_fallback(self):
        doc = {'document_id': '17', 'doc_code': 'MISSING', 'pdf_file': 'uploads/batch/missing.pdf'}
        evidence, notices = selected_evidence({'documents': [doc]}, message({'docId': '17', 'text': 'Claimed source'}))
        self.assertEqual(evidence, [])
        self.assertIn('原件当前无法读取', notices[0])

    def test_ordinary_messages_do_not_open_originals_and_invalid_envelope_is_not_trusted(self):
        with patch('app.business_review.adapter.document_path') as read:
            self.assertEqual(selected_evidence({}, 'hello'), ([], []))
            self.assertEqual(selected_evidence({}, 'hello' + MARKER + '{bad'), ([], []))
        read.assert_not_called()
        self.assertIsNone(consultation_request('changed' + MARKER + json.dumps({'version': 1, 'userText': 'other', 'references': []})))

    def test_offline_runtime_transport_carries_real_quote_and_returns_original_citation(self):
        doc, _ = self.document(['Original fact for consultation'])
        submitted = []
        async def handle(request):
            if request.url.path == '/readyz':
                return httpx.Response(200, json={'configured': True, 'status': 'ready', 'assistant_protocol': ASSISTANT_PROTOCOL})
            submitted.append(json.loads(request.content))
            events = [{'event': 'tool', 'tool': {'name': 'read_authorized_evidence', 'status': 'completed'}},
                      {'event': 'assistant_result', 'answer': 'Source excerpt [E1].'}]
            return httpx.Response(200, text=''.join('data: ' + json.dumps(item) + '\n\n' for item in events))
        async def collect():
            client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
            with patch('app.assistant_service.httpx.AsyncClient', return_value=client), patch(
                    'app.assistant_service.sdk_configured', return_value=True), patch(
                    'app.assistant_service.settings.ASSISTANT_RUNTIME_URL', 'http://offline-runtime'), patch(
                    'app.assistant_service.settings.ASSISTANT_RUNTIME_TOKEN', 'offline-only'), patch(
                    'app.assistant_service.settings.RAG_BASE_URL', ''), patch(
                    'app.assistant_service.settings.RAG_SERVICE_TOKEN', ''):
                return [event async for event in run_agent_events(message({'docId': '17', 'text': 'Client guess'}),
                                                                  {'documents': [doc]})]
        events = asyncio.run(collect())
        self.assertIn('Original fact for consultation', submitted[0]['evidence'][0]['text'])
        self.assertNotIn('Client guess', submitted[0]['evidence'][0]['text'])
        result = next(item for item in events if item['event'] == 'assistant_result')
        self.assertEqual(result['citations'][0]['pdf_file'], doc['pdf_file'])
        self.assertEqual(result['citations'][0]['page'], 1)


if __name__ == '__main__':
    unittest.main()
