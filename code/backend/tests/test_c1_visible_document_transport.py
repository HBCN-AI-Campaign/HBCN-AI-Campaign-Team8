"""Offline SDK transport contract: one authorized case copy, scoped first prompt."""
import json
import unittest
from unittest.mock import patch

from app.business_review.c1 import C1Client, Question, decide


class C1VisibleDocumentTransportTests(unittest.TestCase):
    def test_unknown_association_sends_directory_and_one_full_case_copy(self):
        large_source = "synthetic evidence " + "x" * 2_840_000
        documents = [
            {"doc_code": "DD", "doc_id": 1, "sources": {"clause": {"page": 1, "text": large_source}}},
            {"doc_code": "PAY", "doc_id": 2, "sources": {"clause": {"page": 1, "text": "PAY source"}}},
        ]
        state = json.dumps({"task_id": 1, "task_version": "synthetic", "rules": [],
            "document_index": [{"doc_code": doc["doc_code"], "doc_id": doc["doc_id"]}
                               for doc in documents],
            "documents": documents, "visible_document_codes": []}, ensure_ascii=False)
        client = C1Client(authorized_documents=documents)
        reply = {"items": [{"id": "UNKNOWN", "status": "needs_review", "reason": "Synthetic gap"}]}
        with patch("app.business_review.c1.run_business_analysis", return_value=reply) as sdk:
            result = decide(state, [Question("UNKNOWN", "Synthetic question")], client)
        sent = sdk.call_args.args[1]
        self.assertNotIn("documents", sent)
        self.assertEqual(sent["visible_document_codes"], [])
        self.assertEqual(sent["document_index"], [
            {"doc_code": "DD", "doc_id": 1}, {"doc_code": "PAY", "doc_id": 2}])
        self.assertIs(sent["authorized_evidence"]["documents"], documents)
        self.assertEqual(result["items"]["UNKNOWN"]["status"], "needs_review")
        new_bytes = len(json.dumps(sent, ensure_ascii=False).encode("utf-8"))
        old_bytes = len(json.dumps({**sent, "documents": documents}, ensure_ascii=False).encode("utf-8"))
        self.assertLess(new_bytes, 4_000_000)
        self.assertGreater(old_bytes, 4_000_000)

    def test_hidden_authorized_source_is_still_validated_for_a_conclusion(self):
        documents = [
            {"doc_code": "DD", "doc_id": 1, "fields": {}, "sources": {}},
            {"doc_code": "PAY", "doc_id": 2, "fields": {"amount": "100"},
             "sources": {"amount": {"page": 1, "text": "PAY amount is USD 100"}}},
        ]
        state = json.dumps({"task_id": 1, "task_version": "synthetic", "rules": [],
            "documents": [documents[0]], "visible_document_codes": ["DD"]})
        reply = {"items": [{"id": "RULE", "status": "pass", "reason": "PAY source confirms amount",
                            "evidence_refs": [{"doc_code": "PAY", "page": 1,
                                               "text": "PAY amount is USD 100"}]}]}
        with patch("app.business_review.c1.run_business_analysis", return_value=reply) as sdk:
            row = decide(state, [Question("RULE", "Synthetic question")],
                         C1Client(authorized_documents=documents))["items"]["RULE"]
        self.assertEqual(sdk.call_args.args[1]["visible_document_codes"], ["DD"])
        self.assertNotIn("documents", sdk.call_args.args[1])
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["evidence_refs"], reply["items"][0]["evidence_refs"])

    def test_legacy_direct_client_keeps_inline_documents(self):
        document = {"doc_code": "DD", "fields": {"amount": "100"}}
        state = json.dumps({"documents": [document], "rules": []})
        reply = {"items": [{"id": "RULE", "status": "needs_review", "reason": "Synthetic gap"}]}
        with patch("app.business_review.c1.run_business_analysis", return_value=reply) as sdk:
            decide(state, [Question("RULE", "Synthetic question")], C1Client())
        self.assertEqual(sdk.call_args.args[1]["documents"], [document])
        self.assertNotIn("visible_document_codes", sdk.call_args.args[1])
        self.assertNotIn("authorized_evidence", sdk.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
