"""Provenance and original-identity checks for partial real parser refreshes."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from scripts.compose_business_review_parser_results import compose


class ParserDatasetCompositionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.base={"documents":[dict(type_code=f"TYPE{i}",source_filename=f"doc{i}.pdf",source_sha256=str(i)*64,
            fields=[dict(key="amount",value="100",status="accepted")]) for i in range(7)],
            "implementation_sha256":"a"*64,"implementation_changed_during_run":False,"offline":True}
        self.replacement={**deepcopy(self.base),"documents":[deepcopy(self.base["documents"][2])],
            "implementation_sha256":"b"*64,"implementation_end_sha256":"b"*64,"offline":False,
            "ocr_live":2,"ocr_live_attempts":2,"semantic_live":4,"semantic_live_attempts":4}
        self.replacement["documents"][0]["fields"][0]["value"]="200"

    def write(self,name,value):
        path=self.root/name;path.write_text(json.dumps(value),encoding="utf-8");return path

    def run_composition(self,base=None,replacement=None):
        return compose(self.write("base.json",self.base if base is None else base),
            [self.write("replacement.json",self.replacement if replacement is None else replacement)])

    def test_whole_document_replacement_preserves_component_hashes_and_calls(self):
        result=self.run_composition()
        self.assertIsNone(result["implementation_sha256"])
        self.assertEqual(result["documents"][2],self.replacement["documents"][0])
        self.assertEqual(result["documents"][0],self.base["documents"][0])
        self.assertEqual(result["component_runs"][1]["calls"]["semantic_live_attempts"],4)
        self.assertEqual(result["document_origins"]["TYPE2"],result["component_runs"][1]["sha256"])
        self.assertEqual((result["new_ocr_calls"],result["new_semantic_calls"]),(0,0))
        self.assertEqual(self.base["documents"][2]["fields"][0]["value"],"100")

    def test_different_original_bytes_or_filename_are_rejected(self):
        for key,value in (("source_sha256","f"*64),("source_filename","other.pdf"),("type_code","OTHER")):
            with self.subTest(key=key):
                replacement=deepcopy(self.replacement);replacement["documents"][0][key]=value
                with self.assertRaises(ValueError):self.run_composition(replacement=replacement)

    def test_duplicate_replacements_cannot_silently_choose_the_last_result(self):
        base=self.write("base.json",self.base);replacement=self.write("replacement.json",self.replacement)
        with self.assertRaises(ValueError):compose(base,[replacement,replacement])

    def test_incomplete_or_duplicate_base_is_rejected(self):
        for documents in (self.base["documents"][:6],[*self.base["documents"][:6],self.base["documents"][0]]):
            with self.assertRaises(ValueError):self.run_composition(base={**self.base,"documents":documents})

    def test_changed_implementation_and_bad_original_hashes_are_rejected(self):
        for update in ({"implementation_changed_during_run":True},{"implementation_end_sha256":"c"*64},
                       {"implementation_sha256":"z"*64,"implementation_end_sha256":"z"*64}):
            with self.assertRaises(ValueError):self.run_composition(replacement={**self.replacement,**update})
        replacement=deepcopy(self.replacement);replacement["documents"][0]["source_sha256"]="wrong"
        with self.assertRaises(ValueError):self.run_composition(replacement=replacement)
