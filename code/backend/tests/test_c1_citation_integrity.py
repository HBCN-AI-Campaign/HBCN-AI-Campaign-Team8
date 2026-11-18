"""Synthetic citation regressions; SDK is mocked and no materials are loaded."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.business_review.c1 import (
    C1Client, Question, _consistent_group_result, _evidence_refs_supported, decide,
)


class CitationIntegrityTests(unittest.TestCase):
    def document(self, source=None):
        original = source or {"page": 28, "text": "RMB rate agreed before utilization."}
        if not isinstance(original, dict):
            original = {"page": 28, "text": original}
        original = {"block_id": "ocr-rate-1", "method": "textin_sdk", **original}
        return {"doc_code": "FOL", "fields": {"rate": None},
                "sources": {"rate": original}, "machine_fields": {}}

    def ref(self, **extra):
        return {"doc_code": "FOL", "page": 28, "field_key": "rate",
                "text": "RMB rate agreed before utilization.", **extra}

    def definition(self):
        return {"source_definition": {"sub_rules": [{"seq": 2}]}}

    def item(self, **extra):
        return {"id": "r", "status": "pass", "reason": "Synthetic sourced result",
                "evidence_refs": [self.ref()], "subrule_results": [{"seq": 2,
                    "status": "pass", "reason": "Synthetic subrule result", "evidence_refs": [self.ref()]}], **extra}

    def decide_item(self, item):
        state = {"documents": [self.document()], "rules": [{"rule_id": "r", **self.definition()}]}
        with patch("app.business_review.c1.run_business_analysis", return_value={"items": [item]}) as sdk:
            result = decide(json.dumps(state), [Question("r", "Synthetic comparison")], C1Client())
        sdk.assert_called_once()
        return result["items"]["r"]

    def assert_issue(self, item, expected):
        original = deepcopy(item)
        row = self.decide_item(item)
        expected_status = original['status'] if expected in {'unsupported_evidence', 'unsupported_subrule_evidence'} else 'needs_review'
        self.assertEqual(row["status"], expected_status)
        self.assertNotIn("service_error", row)
        self.assertEqual(row["trace"][-1]["analysis_issue"], expected)
        self.assertEqual(row["trace"][-1]["original_result"], original)
        self.assertEqual([x['status'] for x in row["subrule_results"]],
                         [x['status'] for x in item["subrule_results"]])
        self.assertEqual([[r.get('text') for r in x.get('evidence_refs') or []] for x in row['subrule_results']],
                         [[r.get('text') for r in x.get('evidence_refs') or []] for x in item['subrule_results']])
        self.assertEqual(item, original)
        return row

    def test_structured_excerpt_keys_recurse_to_actual_nested_page(self):
        for key in ("text", "quote", "excerpt", "clause_text"):
            for nested in ({"sources": [self.ref()]}, [self.ref()]):
                with self.subTest(key=key, kind=type(nested).__name__):
                    document = self.document({"page": 28, "block_id": "ocr-rate-1",
                                              "method": "textin_sdk", "cells": {key: nested}})
                    original = deepcopy(document)
                    self.assertTrue(_evidence_refs_supported([self.ref()], [document]))
                    self.assertFalse(_evidence_refs_supported([self.ref(page=27)], [document]))
                    self.assertEqual(document, original)

    def test_nested_source_inherits_real_parent_page(self):
        source = {"page": 28, "block_id": "ocr-rate-1", "method": "textin_sdk",
                  "clause_text": {"sources": [{"text": self.ref()["text"]}]}}
        self.assertTrue(_evidence_refs_supported([self.ref()], [self.document(source)]))

    def test_sibling_page_does_not_get_assigned_to_unlocated_clause(self):
        source = {"clause_text": self.ref()["text"], "cell_sources": {"clause_text": {"page": 28}}}
        self.assertFalse(_evidence_refs_supported([self.ref()], [self.document(source)]))

    def test_wrong_document_page_and_field_stay_rejected(self):
        for changes in ({"doc_code": "OTHER"}, {"page": 27}, {"page": "28"},
                        {"page": True}, {"page": 0}, {"field_key": "other"}):
            with self.subTest(changes=changes):
                self.assertFalse(_evidence_refs_supported([self.ref(**changes)], [self.document()]))

    def test_machine_field_quote_cannot_certify_itself(self):
        document = self.document()
        document['sources'] = {}
        document['machine_fields'] = {'rate': {
            'value': 'RMB rate agreed before utilization.',
            'evidence_refs': [{'page': 28, 'text': 'RMB rate agreed before utilization.'}],
            'candidates': [{'evidence': [{'page': 28, 'text': 'RMB rate agreed before utilization.',
                                         'method': 'vision_image', 'text_origin': 'model_transcription'}]}]}}
        self.assertFalse(_evidence_refs_supported([self.ref()], [document]))

    def test_actual_ocr_block_in_machine_evidence_is_a_source_not_its_ai_copies(self):
        document = self.document()
        document['sources'] = {}
        document['machine_fields'] = {'rate': {
            'evidence_refs': [{'page': 28, 'text': 'RMB rate agreed before utilization.'}],
            'evidence': [{'block_id': 'ocr-rate-1', 'page': 28, 'text': 'RMB rate agreed before utilization.',
                          'method': 'textin_sdk'}]}}
        self.assertTrue(_evidence_refs_supported([self.ref()], [document]))
        self.assertFalse(_evidence_refs_supported([self.ref(text='RMB rate...')], [document]))

    def test_ellipsis_and_truncation_marker_are_not_fuzzy_matched(self):
        for text in ("RMB rate...", "RMB rate […] utilization.", "RMB rate … utilization."):
            with self.subTest(text=text):
                self.assertFalse(_evidence_refs_supported([self.ref(text=text)], [self.document()]))

    def test_no_joining_across_deletion_table_or_checkbox_markup(self):
        # This protects against flattening marked text into a supported quotation.
        # Substring membership alone does not assess unmarked visual deletions.
        for text, quote in (
            ("Four Hundred <del>Forty-six Fens</del>", "Four Hundred Forty-six Fens"),
            ("Four Hundred ~~Forty-six Fens~~", "Four Hundred Forty-six Fens"),
            ("<td>USD</td><td>100</td>", "USD 100"),
            ("☐ 1 year ☒ 5 years", "☒ 1 year"),
        ):
            with self.subTest(source=text):
                self.assertFalse(_evidence_refs_supported([self.ref(text=quote)],
                    [self.document({"page": 28, "clause_text": {"sources": [{"text": text}]}})]))

    def test_html_presentation_is_visible_but_markdown_is_not_generally_stripped(self):
        document = self.document({"page": 28, "text": "A<br>B"})
        self.assertTrue(_evidence_refs_supported([self.ref(text="A B")], [document]))
        for text, rewritten in (("Each **RMB** loan", "Each RMB loan"),):
            with self.subTest(text=text):
                document = self.document({"page": 28, "text": text})
                self.assertTrue(_evidence_refs_supported([self.ref(text=text)], [document]))
                self.assertFalse(_evidence_refs_supported([self.ref(text=rewritten)], [document]))

    def test_model_url_and_bare_source_ref_are_not_source_receipts(self):
        for ref in ({"source_ref": "SRC1"}, {"url": "https://invalid.example/policy", "text": "Policy"}):
            with self.subTest(ref=ref):
                self.assertFalse(_evidence_refs_supported([ref], [self.document()]))

    def test_external_receipt_is_classified_as_excerpt_and_invalid_locator_is_removed(self):
        from app.business_review.c1 import _annotate_evidence_refs
        external = {'SRC1': {'excerpt': 'Policy applies to the facility.', 'page': 4,
                             'source_url': 'https://invalid.example/policy'}}
        valid = {'external_source_ref': 'SRC1', 'page': 4,
                 'text': 'Policy applies to the facility.', 'url': 'https://invalid.example/policy'}
        annotated = _annotate_evidence_refs([valid], [], external)[0]
        self.assertEqual(annotated['verification_status'], 'verified')
        self.assertEqual(annotated['source_kind'], 'external_excerpt')
        self.assertIn('外部来源回执摘录', annotated['verification_note'])
        self.assertEqual(annotated['url'], valid['url'])
        invalid = _annotate_evidence_refs([{**valid, 'page': 5, 'bbox': [0, 0, 1, 1]}], [], external)[0]
        self.assertEqual(invalid['verification_status'], 'unverified')
        self.assertNotIn('page', invalid)
        self.assertNotIn('bbox', invalid)
        self.assertEqual(invalid['url'], valid['url'])

    def test_native_quote_classification_uses_matched_page_and_method_not_document_kind(self):
        from app.business_review.c1 import _annotate_evidence_refs
        document = self.document()
        document['source_context'] = {'source_kind': 'mixed_original_pages', 'pages': [
            {'page': 29, 'text': 'Native second page source sentence.', 'method': 'pdf_text',
             'block_id': 'native-page:synthetic:p29', 'text_origin': 'native_pdf_text'}]}
        refs = [self.ref(), self.ref(page=29, text='Native second page source sentence.',
                                    block_id='model-supplied-id-is-not-a-new-matching-gate')]
        annotated = _annotate_evidence_refs(refs, [document])
        self.assertEqual([r['verification_status'] for r in annotated], ['verified', 'verified'])
        self.assertEqual([r['source_kind'] for r in annotated], ['original_ocr_quote', 'original_native_quote'])
        self.assertIn('PDF 文字层', annotated[1]['verification_note'])
        self.assertIn('不代表业务结论已核实', annotated[1]['verification_note'])

    def test_same_quote_on_different_pages_uses_actual_matching_page(self):
        from app.business_review.c1 import _annotate_evidence_refs
        document = self.document()
        document['source_context'] = {'pages': [
            {'page': 29, 'text': self.ref()['text'], 'method': 'native_text',
             'block_id': 'native-page:synthetic:p29'}]}
        native = _annotate_evidence_refs([self.ref(page=29)], [document])[0]
        ocr = _annotate_evidence_refs([self.ref()], [document])[0]
        self.assertEqual(native['source_kind'], 'original_native_quote')
        self.assertEqual(ocr['source_kind'], 'original_ocr_quote')

    def test_unverified_nested_source_cannot_reach_pdf_locator(self):
        from app.business_review.c1 import _annotate_evidence_refs
        ref = self.ref(text='Invented wording', source={'doc_code': 'FOL', 'page': 28,
                                                        'bbox': [0.1, 0.1, 0.4, 0.2],
                                                        'pdf_file': '/private/FOL.pdf'})
        annotated = _annotate_evidence_refs([ref], [self.document()])[0]
        # The path only appeared in model metadata, not in the authorized run.
        self.assertEqual(annotated['source'], {})
        self.assertNotIn('page', annotated)
        self.assertNotIn('bbox', annotated)

    def test_missing_subrule_is_reported_as_incomplete(self):
        self.assert_issue(self.item(subrule_results=[]), "incomplete_group_result")

    def test_duplicate_unknown_seq_invalid_status_and_empty_reason_are_incomplete(self):
        sub = self.item()["subrule_results"][0]
        for results in ([sub, sub], [{**sub, "seq": 99}], [{**sub, "seq": True}],
                        [{**sub, "status": "unknown"}], [{**sub, "reason": ""}]):
            with self.subTest(results=results):
                self.assert_issue(self.item(subrule_results=results), "incomplete_group_result")

    def test_subrule_quote_mismatch_is_not_reported_as_status_contradiction(self):
        item = self.item()
        item["subrule_results"][0]["evidence_refs"] = [self.ref(text="RMB rate...")]
        row = self.assert_issue(item, "unsupported_subrule_evidence")
        self.assertEqual(row["evidence_refs"][0]['text'], item["evidence_refs"][0]['text'])
        self.assertEqual(row["subrule_results"][0]["evidence_refs"][0]["text"], "RMB rate...")

    def test_pass_with_pending_or_failed_subrule_is_status_inconsistent(self):
        for status in ("needs_review", "fail"):
            with self.subTest(status=status):
                item = self.item()
                item["subrule_results"][0]["status"] = status
                self.assert_issue(item, "inconsistent_group_result")

    def test_fail_without_failed_subrule_and_na_with_applicable_subrule_stay_inconsistent(self):
        for status in ("fail", "not_applicable"):
            with self.subTest(status=status):
                self.assert_issue(self.item(status=status), "inconsistent_group_result")

    def test_correct_group_and_pending_subrule_keep_existing_behavior(self):
        row = self.decide_item(self.item())
        self.assertEqual(row["status"], "pass")
        item = self.item(status="needs_review", review_issue="missing_evidence")
        item["subrule_results"][0].update(status="needs_review", evidence_refs=[])
        row = self.decide_item(item)
        self.assertEqual(row["status"], "needs_review")
        self.assertFalse(any(t.get("analysis_issue") for t in row["trace"]))
        self.assertTrue(_consistent_group_result(item, self.definition(), [self.document()]))

    def test_needs_review_top_and_subrule_refs_are_checked_but_analysis_is_preserved(self):
        bad = self.ref(text='RMB rate agreed...')
        item = self.item(status='needs_review', review_issue='missing_evidence', evidence_refs=[bad])
        item['subrule_results'][0].update(status='needs_review', evidence_refs=[bad])
        row = self.decide_item(item)
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['reason'], item['reason'])
        self.assertEqual(row['subrule_results'][0]['status'], 'needs_review')
        self.assertEqual(row['evidence_refs'][0]['text'], bad['text'])
        self.assertEqual(row['evidence_refs'][0]['verification_status'], 'unverified')
        self.assertIn('未核实', row['evidence_refs'][0]['verification_note'])
        self.assertEqual(row['subrule_results'][0]['evidence_refs'][0]['verification_status'], 'unverified')
        self.assertIn(row['analysis_diagnostics'][0]['code'],
                      {'unsupported_evidence', 'unsupported_subrule_evidence'})

    def test_unmatched_quotes_keep_four_state_status_and_original_result(self):
        for status in ('pass', 'fail', 'not_applicable', 'needs_review'):
            with self.subTest(status=status):
                item = self.item(status=status, evidence_refs=[self.ref(text='No original quote')])
                if status != 'pass':
                    item['subrule_results'][0]['status'] = status
                row = self.decide_item(item)
                self.assertEqual(row['status'], status)
                self.assertEqual(row['reason'], item['reason'])
                self.assertEqual(row['evidence_refs'][0]['text'], 'No original quote')
                self.assertEqual(row['evidence_refs'][0]['verification_status'], 'unverified')

    def test_missing_required_top_citations_keep_existing_technical_diagnostic(self):
        for status in ('pass', 'fail', 'not_applicable'):
            with self.subTest(status=status):
                item = self.item(status=status, evidence_refs=[])
                item['subrule_results'][0]['status'] = status
                row = self.decide_item(item)
                self.assertEqual(row['status'], status)
                self.assertEqual(row['analysis_diagnostics'][0]['code'], 'unsupported_evidence')

    def test_group_structure_issues_keep_existing_needs_review_handling(self):
        item = self.item(subrule_results=[])
        row = self.decide_item(item)
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['analysis_diagnostics'][0]['code'], 'incomplete_group_result')
        inconsistent = self.item()
        inconsistent['subrule_results'][0]['status'] = 'fail'
        row = self.decide_item(inconsistent)
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(row['analysis_diagnostics'][0]['code'], 'inconsistent_group_result')
        self.assertEqual(row['evidence_refs'][0]['verification_status'], 'verified')
        self.assertEqual(row['subrule_results'][0]['evidence_refs'][0]['verification_status'], 'verified')

    def test_invalid_top_quote_keeps_top_level_diagnostic_and_does_not_auto_repair(self):
        row = self.assert_issue(self.item(evidence_refs=[self.ref(page=27)]), "unsupported_evidence")
        self.assertEqual(row["evidence_refs"][0]['text'], self.ref()['text'])
        self.assertEqual(row["evidence_refs"][0]['verification_status'], 'unverified')
        self.assertNotIn('page', row['evidence_refs'][0])
        self.assertNotIn('bbox', row['evidence_refs'][0])

    def test_subrule_wrong_document_or_page_is_not_replaced_by_valid_top_reference(self):
        for changes in ({"doc_code": "OTHER"}, {"page": 27}):
            with self.subTest(changes=changes):
                item = self.item()
                item["subrule_results"][0]["evidence_refs"] = [self.ref(**changes)]
                self.assert_issue(item, "unsupported_subrule_evidence")

    def test_status_contradiction_is_not_hidden_by_unmatched_subrule_quote(self):
        item = self.item()
        item["subrule_results"][0].update(status="fail", evidence_refs=[self.ref(text="not in source")])
        self.assert_issue(item, "inconsistent_group_result")

    def test_valid_fail_and_not_applicable_groups_keep_existing_behavior(self):
        for status in ("fail", "not_applicable"):
            with self.subTest(status=status):
                item = self.item(status=status)
                item["subrule_results"][0]["status"] = status
                self.assertEqual(self.decide_item(item)["status"], status)

    def test_rule_prompt_requests_verbatim_subrule_quotes_and_no_url_receipt_substitute(self):
        from app.assistant_business import _business_instructions
        prompt = _business_instructions("rule_review")
        self.assertIn("Quote source text verbatim", prompt)
        self.assertIn("reuse the same exact source sentence", prompt)
        self.assertIn("insert ellipsis/truncation markers", prompt)
        self.assertIn("URL alone is not a source receipt", prompt)
