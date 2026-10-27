"""Creation corrections must select existing receipt evidence, never invent it."""
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.parsing.jobs import verified_document


class CreationConfirmationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        original=root/'material.pdf'
        original.write_bytes(b'synthetic original, no OCR')
        self.sha=hashlib.sha256(original.read_bytes()).hexdigest()
        self.old_source={'page':1,'bbox':[.1,.1,.3,.2]}
        self.new_source={'page':2,'bbox':[.1,.2,.4,.3]}
        self.field=dict(key='amount',label='金额',value='100.00',data_type='money',
            required=True,status='accepted',issues=[],source=self.old_source,
            candidates=[dict(normalized_value='120.00',source=self.new_source,issues=[])])
        self.original=dict(doc_code='PI-1',type_code='PAYMENT_INSTRUCTION',
            pdf_file='uploads/material.pdf',source_sha256=self.sha,schema_version='synthetic/1',
            fields=[self.field],issues=[])
        self.doc=SimpleNamespace(parse_run_id='synthetic',doc_code='PI-1',
            type_code='PAYMENT_INSTRUCTION',pdf_file='uploads/material.pdf',
            fields={'amount':'100.00'},field_confirmations={},field_sources={},field_evidence={})
        self.uploads=patch('app.config.UPLOAD_DIR',root)
        self.uploads.start();self.addCleanup(self.uploads.stop)
        self.receipt=patch('app.parsing.jobs.read_run',side_effect=lambda *a:{
            'id':'synthetic','state':'completed','result':{'documents':[deepcopy(self.original)]}})
        self.receipt.start();self.addCleanup(self.receipt.stop)

    def evidence(self):
        return {'source_sha256':self.sha,'source':deepcopy(self.new_source)}

    def test_unchanged_value_keeps_machine_fact_and_server_source(self):
        self.doc.field_sources={'amount':{'page':999}}
        fields,sources=verified_document(self.doc,7)
        self.assertEqual(fields['amount'],'100.00')
        self.assertEqual(fields['_parsing']['fields']['amount']['status'],'accepted')
        self.assertEqual(sources['amount'],self.old_source)

    def test_changed_value_with_note_is_saved_unverified_without_old_location(self):
        self.doc.fields['amount']='120.00'
        self.doc.field_confirmations={'amount':'已核对'}
        fields,sources=verified_document(self.doc,7)
        self.assertEqual(fields['amount'],'120.00')
        audit=fields['_parsing']['fields']['amount']
        self.assertEqual(audit['status'],'needs_review')
        self.assertEqual(audit['machine'],self.field)
        self.assertIsNone(audit['confirmed_by'])
        self.assertNotIn('amount',sources)
        self.assertIn('amount',fields['_parsing']['unresolved_fields'])
        self.assertNotEqual(fields['_rule_fields']['amount']['status'],'accepted')

    def test_changed_value_without_note_remains_available_for_review(self):
        self.doc.fields['amount']='120.00'
        fields,sources=verified_document(self.doc,7)
        self.assertEqual(fields['amount'],'120.00')
        self.assertEqual(fields['_parsing']['fields']['amount']['status'],'needs_review')
        self.assertNotIn('amount',sources)

    def test_changed_value_selected_clean_receipt_evidence_confirms_with_empty_reason(self):
        self.doc.fields['amount']='120.00'
        self.doc.field_evidence={'amount':self.evidence()}
        fields,sources=verified_document(self.doc,7)
        self.assertEqual(fields['_parsing']['fields']['amount']['status'],'confirmed')
        self.assertEqual(fields['_parsing']['fields']['amount']['confirmed_by'],7)
        self.assertEqual(sources['amount'],self.new_source)
        self.assertEqual(fields['_rule_fields']['amount']['status'],'accepted')
        self.assertEqual(fields['_parsing']['fields']['amount']['machine'],self.field)

    def test_wrong_document_forged_location_bad_candidate_and_wrong_value_do_not_confirm(self):
        for bad in ('sha','location','issues','superseded','value','bbox'):
            with self.subTest(bad=bad):
                self.doc.fields['amount']='120.00'
                self.doc.field_evidence={'amount':self.evidence()}
                candidate=self.field['candidates'][0]
                saved=deepcopy(candidate)
                if bad=='sha':self.doc.field_evidence['amount']['source_sha256']='wrong'
                elif bad=='location':self.doc.field_evidence['amount']['source']['page']=3
                elif bad=='issues':candidate['issues']=['VALUE_SOURCE_MISMATCH']
                elif bad=='superseded':candidate['superseded']=True
                elif bad=='value':self.doc.fields['amount']='130.00'
                elif bad=='bbox':
                    candidate['source']['bbox']=[-1,0,2,1]
                    self.doc.field_evidence['amount']['source']=deepcopy(candidate['source'])
                try:
                    fields,sources=verified_document(self.doc,7)
                    self.assertEqual(fields['_parsing']['fields']['amount']['status'],'needs_review')
                    self.assertNotIn('amount',sources)
                finally:
                    self.field['candidates'][0]=saved

    def test_note_cannot_confirm_unchanged_unresolved_machine_value(self):
        self.field['status']='needs_review'
        self.doc.field_confirmations={'amount':'已看过原件'}
        fields,_=verified_document(self.doc,7)
        self.assertEqual(fields['_parsing']['fields']['amount']['status'],'needs_review')
        self.assertIsNone(fields['_parsing']['fields']['amount']['confirmed_by'])


if __name__=='__main__':unittest.main()
