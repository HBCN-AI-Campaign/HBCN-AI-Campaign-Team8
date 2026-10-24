import json
import unittest
from unittest.mock import patch

from app.business_review.decision import semantic_refs
from app.business_review.llm import SharedAIJudgment, evidence_payload
from app.business_review.rules import evaluate
from tests.test_business_review_payee import payee_snapshot
from tests.test_business_review import fact


class SharedBusinessLLMTests(unittest.IsolatedAsyncioTestCase):
    async def test_scoped_interest_uses_all_selected_clause_sources_in_shared_adapter(self):
        from tests.test_business_review_terms import term_fixture, add_field
        from tests.test_business_review_facility import prepare
        task, receipt = term_fixture()
        add_field(task, receipt, 1, 'interest_rate', 'Ordinary fixed interest 3%.')
        snapshot = prepare(task, receipt)
        expected = semantic_refs(snapshot, 'A10')
        self.assertGreater(len(expected), 19)
        async def execution(prompt, context, instructions, **options):
            chunks = options['retrieve'](context, prompt, [])
            self.assertEqual(set(json.loads(prompt)['required_evidence_refs']), expected)
            carried = {f['ref'] for c in chunks[1:] for f in json.loads(c['text'])['fields']}
            self.assertEqual(carried, expected)
            contents = ' '.join(c['text'] for c in chunks[1:])
            self.assertIn('Ordinary interest is agreed by the Lender and Borrower.', contents)
            self.assertIn('Default interest is 150%', contents)
            self.assertIn('including any extension or rollover', contents)
            answer = dict(status='pending', reason='Synthetic routing only', evidence_refs=sorted(expected),
                          model_version='synthetic', probability=None)
            yield dict(event='assistant_result', answer=json.dumps(answer),
                       citations=[dict(reference_id=f'E{i+1}') for i in range(len(chunks))])
        finding = next(f for f in evaluate(snapshot) if f.id == 'A10')
        with patch.dict('os.environ', {'BUSINESS_REVIEW_LLM_ENABLED': 'true'}), \
                patch('app.assistant_execution.execute_events', execution):
            answer = await SharedAIJudgment().judge(snapshot, finding)
        self.assertIsNotNone(answer)

    async def test_complete_date_context_is_grouped_by_file_page_without_dropping_any_field(self):
        from tests.test_business_review_dates import timing_snapshot, finding
        snapshot=timing_snapshot("Shipment then T/T within 3 months");snapshot.allow_gold=False
        for doc in snapshot.documents:
            for evidence in doc.sources.values():
                evidence.verification="reviewer" if evidence.field=="trade_terms_scope" else "ocr"
                evidence.confidence=.99
        expected=semantic_refs(snapshot,"T04")
        self.assertGreater(len(expected),19)
        async def execution(prompt,context,instructions,**options):
            payload=json.loads(prompt);chunks=options["retrieve"](context,prompt,[])
            self.assertLessEqual(len(chunks),20)
            self.assertEqual(set(payload["required_evidence_refs"]),expected)
            carried=set()
            for chunk in chunks[1:]:
                for field in json.loads(chunk["text"])["fields"]:
                    carried.add(field["ref"])
                    source=next(e for d in snapshot.documents for e in d.sources.values() if e.ref==field["ref"])
                    self.assertEqual((chunk["source"],chunk["page"]),(source.file,source.page))
            self.assertEqual(carried,expected)
            answer={"status":"pending","reason":"synthetic complete-context routing only", "evidence_refs":sorted(expected),"model_version":"synthetic","probability":None}
            yield {"event":"assistant_result","answer":json.dumps(answer),"citations":[{"reference_id":f"E{i+1}"} for i in range(len(chunks))]}
        with patch.dict("os.environ",{"BUSINESS_REVIEW_LLM_ENABLED":"true"}),patch("app.assistant_execution.execute_events",execution):
            answer=await SharedAIJudgment().judge(snapshot,finding(snapshot))
        self.assertIsNotNone(answer)
        self.assertEqual(set(answer.evidence_refs),expected)

    async def call(self,change=None):
        snapshot=payee_snapshot();snapshot.allow_gold=False
        fact(snapshot,"PI1","payee_bank","示例银行")
        for doc in snapshot.documents:
            for evidence in doc.sources.values():
                evidence.verification="reviewer" if evidence.field=="trade_terms_scope" else "ocr"
                evidence.confidence=.99
        finding=next(f for f in evaluate(snapshot) if f.rule_id=="T12")
        expected=sorted(semantic_refs(snapshot,"T12"))
        captured={}
        async def execution(prompt,context,instructions,**options):
            payload=json.loads(prompt);captured.update(payload)
            self.assertEqual(payload['required_evidence_refs'],expected)
            self.assertEqual(payload['response_template']['evidence_refs'],expected)
            evidence=options['retrieve'](context,prompt,[])
            self.assertEqual(len(evidence),len(expected)+1)
            answer={'status':'pass','reason':'synthetic bank alias [E1]','evidence_refs':expected,
                'model_version':'synthetic-test','probability':None}
            citations=[{'reference_id':f'E{i+1}'} for i in range(len(evidence))]
            if change:change(answer,citations)
            yield {'event':'assistant_result','answer':json.dumps(answer),'citations':citations}
        with patch.dict('os.environ',{'BUSINESS_REVIEW_LLM_ENABLED':'true'}),patch('app.assistant_execution.execute_events',execution):
            result=await SharedAIJudgment().judge(snapshot,finding)
        return result,captured

    async def test_prompt_separates_display_citations_from_exact_field_references(self):
        answer,captured=await self.call()
        self.assertIsNotNone(answer)
        self.assertEqual(answer.evidence_refs,captured['required_evidence_refs'])
        self.assertNotIn('E1',captured['required_evidence_refs'])

    async def test_mixed_display_and_field_references_are_still_rejected(self):
        def change(answer,citations):answer['evidence_refs']+=['E1','E2']
        answer,_=await self.call(change)
        self.assertIsNone(answer)

    async def test_missing_public_citation_or_field_reference_is_rejected(self):
        def missing_citation(answer,citations):citations.pop()
        def missing_field(answer,citations):answer['evidence_refs'].pop()
        for change in (missing_citation,missing_field):
            with self.subTest(change=change.__name__):
                answer,_=await self.call(change)
                self.assertIsNone(answer)


class AmountWordsScopeTests(unittest.IsolatedAsyncioTestCase):
    def snapshot(self):
        from app.business_review.dataset import gold_snapshot
        snapshot=gold_snapshot('9');snapshot.allow_gold=False
        for key,value in [('amount','123.45'),('currency','USD'),
                          ('amount_in_words','One hundred twenty-three US dollars and forty-five cents')]:
            fact(snapshot,'PI1',key,value,verification='ocr')
            next(d for d in snapshot.documents if d.doc_code=='PI1').sources[key].confidence=.99
        return snapshot

    async def test_amount_scope_uses_complete_text_and_never_forces_a_verdict(self):
        from copy import deepcopy
        for status in ('pass','fail','pending'):
            with self.subTest(status=status):
                snapshot=self.snapshot();before=deepcopy(snapshot.model_dump())
                refs=sorted(semantic_refs(snapshot,'B02'))
                finding=next(f for f in evaluate(snapshot) if f.id=='B02')
                self.assertNotIn('条款语义',finding.reason)
                async def execution(prompt,context,instructions,**options):
                    self.assertIn('本项只核对',instructions)
                    self.assertIn('不能额外要求人民币必须中文大写',instructions)
                    self.assertIn('逐份检查全部提供的支付指令',instructions)
                    self.assertIn('不得删去影响数值或币种的任何文字',instructions)
                    chunks=options['retrieve'](context,prompt,[])
                    carried=[json.loads(c['text']) for c in chunks[1:]]
                    self.assertEqual({c['ref'] for c in carried},set(refs))
                    self.assertIn('One hundred twenty-three US dollars and forty-five cents',
                                  [c['value'] for c in carried])
                    yield dict(event='assistant_result',answer=json.dumps(dict(status=status,
                        reason='Synthetic verdict preservation; no model quality claim',evidence_refs=refs,
                        model_version='synthetic',probability=None)),
                        citations=[dict(reference_id=f'E{i+1}') for i in range(len(chunks))])
                with patch.dict('os.environ',{'BUSINESS_REVIEW_LLM_ENABLED':'true'}), \
                     patch('app.assistant_execution.execute_events',execution):
                    answer=await SharedAIJudgment().judge(snapshot,finding)
                self.assertEqual(answer.status,status)
                self.assertEqual(snapshot.model_dump(),before)

    async def test_invalid_amount_or_nontext_fields_cannot_reach_either_model(self):
        for key,value in [('amount','NaN'),('amount','1e3'),('amount',-1),('amount','USD 123.45'),
                          ('currency',123),('currency','  '),('amount_in_words',123),('amount_in_words','   ')]:
            with self.subTest(key=key,value=value):
                snapshot=self.snapshot();fact(snapshot,'PI1',key,value,verification='ocr')
                next(d for d in snapshot.documents if d.doc_code=='PI1').sources[key].confidence=.99
                self.assertIsNone(semantic_refs(snapshot,'B02'))
                finding=next(f for f in evaluate(snapshot) if f.id=='B02')
                with patch.dict('os.environ',{'BUSINESS_REVIEW_LLM_ENABLED':'true'}), \
                     patch('app.assistant_execution.execute_events',side_effect=AssertionError('No model call')):
                    self.assertIsNone(await SharedAIJudgment().judge(snapshot,finding))

    async def test_every_payment_requires_its_own_complete_amount_evidence(self):
        from copy import deepcopy
        snapshot=self.snapshot();extra=deepcopy(next(d for d in snapshot.documents if d.doc_code=='PI1'))
        extra.doc_code='PI2';extra.sources={};extra.fields={};snapshot.documents.append(extra)
        for key,value in [('amount','67.89'),('currency','USD'),('amount_in_words','Sixty-seven US dollars and eighty-nine cents')]:
            fact(snapshot,'PI2',key,value,verification='ocr');extra.sources[key].confidence=.99
        refs=semantic_refs(snapshot,'B02')
        self.assertEqual(len(refs),6)
        extra.sources['amount_in_words'].confidence=.89
        self.assertIsNone(semantic_refs(snapshot,'B02'))


class BusinessEvidenceBudgetTests(unittest.TestCase):
    def evidence(self,count=24):
        from app.business_review.contracts import Evidence
        return [Evidence(ref=f"CT1.field{i}",doc_code="CT1",field=f"field{i}",value=str(i),file="contract.pdf",page=1,quote=f"source {i}") for i in range(count)]

    def test_long_page_is_split_at_field_boundaries(self):
        evidence=self.evidence()
        for e in evidence:e.quote="原件文字"*200
        chunks=evidence_payload(evidence)
        self.assertIsNotNone(chunks);self.assertGreater(len(chunks),1)
        self.assertTrue(all(len(c["text"])<=4000 for c in chunks))
        carried=[f["ref"] for c in chunks for f in json.loads(c["text"])["fields"]]
        self.assertEqual(carried,[e.ref for e in evidence])

    def test_single_oversized_field_abstains_without_truncation(self):
        for count in (1,24):
            evidence=self.evidence(count);evidence[-1].quote="x"*4000
            self.assertIsNone(evidence_payload(evidence))

    def test_more_than_nineteen_source_pages_cannot_be_silently_truncated(self):
        evidence=self.evidence()
        for i,e in enumerate(evidence):e.page=i+1
        self.assertIsNone(evidence_payload(evidence))
