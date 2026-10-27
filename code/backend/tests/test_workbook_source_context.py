"""Offline checks at the field/C1 SDK boundaries; no OCR or model calls."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.business_review.c1 import C1Client
from app.business_review.c1_rule_review import _finding_source_rows, review_rules
from app.parsing.pipeline import resolve_parse_fields
from app.parsing.source_context import field_source_context
from app.parsing.registry import FIELDS


class WorkbookSourceContextTests(unittest.TestCase):
    def test_production_rules_generate_both_historical_groups_and_send_them_to_c1(self):
        from app.rule_engine.runner import run_all
        from app.business_review.service import _finding
        from app.business_review.c1_workflow import run_c1

        documents = [SimpleNamespace(doc_code=code, type_code=code, pdf_file=None,
            fields=fields, field_sources={}, field_verifications=[]) for code, fields in (
                ('DRAWDOWN_INSTRUCTION', {'currency': 'CNY', 'amount': '1',
                                           'commitment': 'synthetic commitment'}),
                ('PAYMENT_INSTRUCTION', {'currency': 'USD', 'amount': '1'}))]
        task = SimpleNamespace(id=8, task_code='PRODUCTION-SOURCE-ROUTE-OFFLINE', borrower='fixture',
            drawdown_currency='CNY', drawdown_amount='1', documents=documents)
        # Use the production registry/runner and finding conversion. No manually
        # synthesized source IDs or pre-decided applicability conclusions.
        findings = [_finding(row) for row in run_all(documents)]
        ids = ('DRAWDOWN__COMMITMENT_TEXT', 'DRAWDOWN_VS_PAYMENT__CURRENCY')
        original = {f['rule_id']: copy.deepcopy(f) for f in findings if f['rule_id'] in ids}
        self.assertEqual(set(original), set(ids))
        self.assertEqual(original[ids[0]]['raw_status'], 'warn')
        self.assertEqual(original[ids[1]]['raw_status'], 'skip')
        jev_questions, sdk_items = {}, {}

        def jev(request):
            jev_questions.update(json.loads(request.content)['questions'])
            return httpx.Response(400)

        def sdk(operation, payload):
            sdk_items.update({item['id']: item for item in payload['items']})
            return {'items': [{'id': item['id'], 'status': 'needs_review',
                'reason': 'offline route fixture; applicability remains SDK-owned'}
                for item in payload['items']], 'model_trace': [], 'error': None}

        client = C1Client('https://jev.test/v1', 'synthetic', '', '', transport=httpx.MockTransport(jev))
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.C1Client', return_value=client), \
             patch('app.business_review.c1.run_business_analysis', side_effect=sdk):
            output = run_c1(task, findings, None, review_all=True)
        for rid, row_number in zip(ids, (40, 41)):
            self.assertIn(rid, jev_questions)
            self.assertIn(rid, sdk_items)
            source = sdk_items[rid]['rule_result']
            self.assertEqual(source['source_definition']['sub_rules'][0]['must_do'], 0)
            self.assertEqual(source['source_mapping_rows'][0]['source_row'], row_number)
            self.assertEqual(source['source_mapping_rows'][0]['source_sheet'], '表格_20261024 (5)')
            finding = next(f for f in findings if f['rule_id'] == rid)
            self.assertEqual(finding['status'], 'needs_review')
            self.assertEqual(finding['rule_result_before_c1']['raw_status'], original[rid]['raw_status'])
            self.assertFalse(any(row['rule_id'] == rid for row in output['skipped']))

    def test_field_sdk_receives_original_reference_rows_without_filling_values(self):
        for code in FIELDS:
            with self.subTest(type_code=code):
                source = {'documents': [{'doc_code': code, 'type_code': code,
                    'fields': [{'key': 'amount', 'value': None, 'status': 'needs_review',
                                'absence_kind': 'unknown', 'issues': ['UNRESOLVED']}]}]}
                original = copy.deepcopy(source)
                captured = []

                def sdk(operation, payload):
                    captured.append(payload)
                    return {'items': [], 'model_trace': []}

                output = resolve_parse_fields(source, sdk)
                self.assertEqual(source, original)
                reference = captured[0]['field_source_context']
                self.assertEqual(reference, field_source_context(code))
                self.assertTrue(reference['references'])
                self.assertIn('不是本次单据事实或待填值', reference['scope'])
                field = next(f for f in output['documents'][0]['fields'] if f['key'] == 'amount')
                self.assertIsNone(field['value'])
                self.assertEqual(field['absence_kind'], 'unknown')
                self.assertNotEqual(field['status'], 'accepted')

    def test_reference_conflicts_and_blank_cells_are_not_silently_normalized(self):
        customs = field_source_context('CUSTOMS_DECLARATION')['references']
        identification = next(r for r in customs if r['source_sheet'] == '报关单')
        row = next(r for r in identification['rows'] if r['source_row'] == 7)
        self.assertEqual(row['source_cells']['A'], '销售方/卖方/服务提供方')
        self.assertEqual(row['source_cells']['B'], '启运国(地区)')
        overview = next(r for r in customs if r['source_sheet'] == '文件字段总览-修正版')
        continuation = next(r for r in overview['rows'] if r['source_row'] == 87)
        self.assertEqual(continuation['source_cells'], {'A': None, 'B': None, 'C': None, 'D': '订单号'})
        waybill = next(r for r in field_source_context('WAYBILL')['references'] if r['source_sheet'] == '运单')
        self.assertEqual(next(r for r in waybill['rows'] if r['source_row'] == 10)['source_cells'],
                         {'A': '金额', 'B': '/', 'C': '文件中不存在'})
        # Returned reference objects cannot mutate the shared source cache.
        waybill['rows'].clear()
        self.assertTrue(field_source_context('WAYBILL')['references'][0]['rows'])

    def test_all_rule_source_cells_and_field_references_reach_c1_sdk(self):
        mapping = _finding_source_rows()
        # Two historical source groups have no website finding. Exercise their
        # existing exact-ID source lookup without adding a production finding.
        ids = sorted({r['website_finding_id'] or r['business_group_id'] for r in mapping})
        findings = [{'rule_id': rid, 'status': 'needs_review', 'raw_status': 'warn'} for rid in ids]
        documents = [SimpleNamespace(doc_code=code, type_code=code, pdf_file=None,
            fields={d['key']: None for d in definitions}, field_sources={}, field_verifications=[])
            for code, definitions in FIELDS.items()]
        task = SimpleNamespace(id=8, task_code='SOURCE-TRANSPORT-SYNTHETIC', borrower='fixture',
            drawdown_currency='CNY', drawdown_amount='1', documents=documents)
        original = copy.deepcopy([d.fields for d in documents])
        captured_rows, captured_documents = {}, {}

        def sdk(operation, payload):
            for rule in payload['rules']:
                for row in rule['source_mapping_rows']:
                    captured_rows[row['subrule_id']] = row
            for document in payload['documents']:
                captured_documents[document['type_code']] = document
            return {'items': [{'id': item['id'], 'status': 'needs_review', 'reason': 'fixture'}
                              for item in payload['items']], 'model_trace': [], 'error': None}

        client = C1Client('https://jev.test/v1', 'synthetic', '', '',
                         transport=httpx.MockTransport(lambda request: httpx.Response(400)))
        self.addCleanup(client.close)
        with patch('app.business_review.c1.run_business_analysis', side_effect=sdk):
            result = review_rules(task, findings, client)
        self.assertEqual(set(captured_rows), {r['subrule_id'] for r in mapping})
        for row in mapping:
            received = captured_rows[row['subrule_id']]
            self.assertEqual(received['source_cells'], row['source_cells'])
            self.assertEqual(received['source_sheet'], '表格_20261024 (5)')
            self.assertEqual(received['source_cells']['F'], row['must_do'])
        self.assertEqual(len(captured_rows), 86)
        for code, document in captured_documents.items():
            self.assertEqual(document['field_source_context'], field_source_context(code))
        self.assertEqual(set(captured_documents), set(FIELDS))
        self.assertEqual([d.fields for d in documents], original)
        self.assertTrue(all(row['status'] == 'needs_review' for row in result['items'].values()))


if __name__ == '__main__':
    unittest.main()
