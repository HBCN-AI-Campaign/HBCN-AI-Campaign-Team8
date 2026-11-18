"""Offline dependency retrieval inputs: current facts, finite queries, exact sources."""
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.business_review.rule_data_dependencies import (
    DependencyUnavailable, load_rule_data_dependency,
)


DOCUMENT_ID = '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc'
SHA = 'd' * 64
DEPENDENCY = {'document_id': DOCUMENT_ID, 'content_sha256': SHA,
              'purpose': '核对当前交易主体及适用名单', 'applicability': '按支付日及结算国家适用'}


def document(code, **fields):
    return SimpleNamespace(doc_code=code, fields=fields, field_sources={}, field_verifications=[])


def response(*, text='Original approved list excerpt.', sha=SHA, doc_id=DOCUMENT_ID, chunk='chunk-1', **extra):
    result = Mock()
    result.json.return_value = {'sources': [{'document_id': doc_id, 'content_sha256': sha,
        'page': 2, 'chunk_id': chunk, 'content': text}], **extra}
    return result


@contextmanager
def retrieval(responses=None, *, published=True):
    db = Mock()
    db.__enter__ = Mock(return_value=db)
    db.__exit__ = Mock(return_value=False)
    with patch('app.database.SessionLocal', return_value=db), \
         patch('app.assistant_rag_submissions.validate_published_document',
               return_value=SimpleNamespace(title='Approved source') if published else None) as validate, \
         patch('app.business_review.rule_data_dependencies.settings', SimpleNamespace(
             RAG_BASE_URL='http://rag.test', RAG_SERVICE_TOKEN='test-only', ASSISTANT_RAG_REQUEST_TIMEOUT=2)), \
         patch('app.business_review.rule_data_dependencies.httpx.post',
               side_effect=responses if responses is not None else lambda *args, **kwargs: response()) as post:
        yield post, validate


class DependencyQueryInputTests(unittest.TestCase):
    def test_long_eight_document_case_uses_short_current_facts_without_raw_prose(self):
        docs = [document(f'DOC-{i}', seller=f'Current Seller {i}', payment_date='2023-10-24',
                         beneficiary_country='Bermuda', currency='USD',
                         contract_terms='UNRELATED OLD TEXT ' * 2000,
                         goods_or_service='UNRELATED GOODS ' * 2000) for i in range(8)]
        task = SimpleNamespace(documents=docs, customer_name_en='Case Customer', case_customer_no='001-777')
        saved = deepcopy([doc.fields for doc in docs])
        with retrieval() as (post, validate):
            result = load_rule_data_dependency(DEPENDENCY, task)
        post.assert_called_once()
        query = post.call_args.kwargs['json']['query']
        self.assertLessEqual(len(query), 4000)
        for i in range(8):
            self.assertIn(f'Current Seller {i}', query)
        for value in ('Case Customer', 'Bermuda', '2023-10-24', 'USD', DEPENDENCY['purpose'], DEPENDENCY['applicability']):
            self.assertIn(value, query)
        self.assertEqual(query.count('2023-10-24'), 1)
        self.assertNotIn('UNRELATED', query)
        self.assertNotIn('001-777', query)
        self.assertEqual(post.call_args.kwargs['json']['document_ids'], [DOCUMENT_ID])
        self.assertEqual(validate.call_args.args[1:], (DOCUMENT_ID, SHA))
        self.assertEqual([doc.fields for doc in docs], saved)
        self.assertFalse(result['retrieval_coverage']['exhaustive'])
        self.assertIn('未扫描材料全部正文', result['passages'][0]['retrieval_notice'])

    def test_human_correction_and_explicit_empty_never_restore_old_machine_party(self):
        doc = document('PI-1', payee='Corrected Party', remitter=None,
            _field_edits=[{'field_key': 'payee'}, {'field_key': 'remitter'}],
            _parsing={'fields': {
                'payee': {'final_value': 'Old Payee', 'machine': {'effective_value': 'Old Payee'}},
                'remitter': {'final_value': 'Old Remitter', 'machine': {'effective_value': 'Old Remitter'}},
                'seller': {'machine': {'effective_value': 'Selected Seller'}, 'candidates': [{'value': 'Rejected Seller'}]},
            }})
        with retrieval() as (post, _):
            load_rule_data_dependency(DEPENDENCY, SimpleNamespace(documents=[doc], customer_name_zh='当前建单客户'))
        query = post.call_args.kwargs['json']['query']
        self.assertIn('Corrected Party', query)
        self.assertIn('Selected Seller', query)
        self.assertIn('当前建单客户', query)
        for old in ('Old Payee', 'Old Remitter', 'Rejected Seller'):
            self.assertNotIn(old, query)

    def test_structured_names_keep_current_aliases_but_not_sources_or_candidates(self):
        doc = document('FOL-1', borrowers=[{'value': {'name': 'Legal Party', 'name_local': '中文名', 'short_name': 'LP'},
            'sources': {'name': {'raw_value': 'Old Source Name'}}, 'candidates': [{'name': 'Old Candidate'}]}],
            borrower_allocations=[{'value': {'borrower_name': 'Legal Party', 'facility_name': 'LONG FACILITY ' * 1000}}],
            line_items=[{'name': 'Product Name Is Not A Party', 'description': 'Unrelated goods'}])
        with retrieval() as (post, _):
            load_rule_data_dependency(DEPENDENCY, SimpleNamespace(documents=[doc]))
        query = post.call_args.kwargs['json']['query']
        for name in ('Legal Party', '中文名', 'LP'):
            self.assertIn(name, query)
        self.assertEqual(query.count('Legal Party'), 1)
        self.assertNotIn('Old', query)
        self.assertNotIn('LONG FACILITY', query)
        self.assertNotIn('Product Name Is Not A Party', query)

    def test_actual_registry_jurisdictions_and_bank_codes_are_current_lookup_facts(self):
        doc = document('SUPPORTING-1', country_of_departure='Bermuda', destination='Shanghai, China',
                       payee_bank_code='EXAMPLE01', lender_branch='Lender Branch', allowed_currencies=['USD', 'CNY'])
        with retrieval([response(warnings=None)]) as (post, _):
            load_rule_data_dependency(DEPENDENCY, SimpleNamespace(documents=[doc]))
        query = post.call_args.kwargs['json']['query']
        for value in ('Bermuda', 'Shanghai, China', 'EXAMPLE01', 'Lender Branch', 'USD', 'CNY'):
            self.assertIn(value, query)

    def test_whole_fact_batches_retain_last_document_and_exact_filter_on_every_query(self):
        names = [f'Party-{i}-' + chr(65 + i) * 1150 for i in range(8)]
        task = SimpleNamespace(documents=[document(f'PI-{i}', payee=name) for i, name in enumerate(names)])
        with retrieval() as (post, _):
            result = load_rule_data_dependency(DEPENDENCY, task)
        self.assertGreater(post.call_count, 1)
        self.assertLessEqual(post.call_count, 4)
        queries = [call.kwargs['json']['query'] for call in post.call_args_list]
        for name in names:
            self.assertEqual(sum(name in query for query in queries), 1)
        for call in post.call_args_list:
            self.assertLessEqual(len(call.kwargs['json']['query']), 4000)
            self.assertEqual(call.kwargs['json']['document_ids'], [DOCUMENT_ID])
            self.assertIn(DEPENDENCY['applicability'], call.kwargs['json']['query'])
        self.assertEqual(len(result['passages']), 1)  # repeated original chunk remains one source
        self.assertEqual(result['retrieval_coverage']['query_count'], post.call_count)

    def test_oversize_atomic_name_and_query_budget_do_not_silently_drop_entities(self):
        for docs, expected in (([document('PI', payee='A' * 4001)], '单个'),
                               ([document(f'PI-{i}', payee=f'{i}' + 'A' * 2000) for i in range(5)], '四次')):
            with self.subTest(expected=expected), retrieval() as (post, _):
                with self.assertRaisesRegex(DependencyUnavailable, expected):
                    load_rule_data_dependency(DEPENDENCY, SimpleNamespace(documents=docs))
                post.assert_not_called()

    def test_empty_retrieval_is_not_a_negative_list_check(self):
        empty = Mock()
        empty.json.return_value = {'sources': [], 'evidence_status': 'insufficient'}
        with retrieval([empty]) as (post, _):
            with self.assertRaisesRegex(DependencyUnavailable, '未命中不能作为名单排除') as failure:
                load_rule_data_dependency(DEPENDENCY, SimpleNamespace(documents=[]))
        self.assertEqual(failure.exception.status, 'no_match')
        self.assertEqual(failure.exception.title, 'Approved source')
        post.assert_called_once()

    def test_document_only_lookup_uses_rule_description_and_whole_facts_with_long_prompt(self):
        dependency = {key: DEPENDENCY[key] for key in ('document_id', 'content_sha256')}
        rule = {'description': 'Test listed party', 'ai_prompt': 'LONG PROMPT ' * 400}
        task = SimpleNamespace(documents=[], customer_name_en='Sample Name')
        with retrieval() as (post, _):
            result = load_rule_data_dependency(dependency, task, rule=rule)
        self.assertIn('Test listed party', post.call_args.kwargs['json']['query'])
        self.assertIn('Sample Name', post.call_args.kwargs['json']['query'])
        self.assertNotIn('LONG PROMPT', post.call_args.kwargs['json']['query'])
        self.assertIn('完整审核提示词', result['passages'][0]['retrieval_notice'])
        self.assertRegex(result['passages'][0]['external_source_ref'], r'^KB-[0-9a-f]{24}$')

    def test_an_empty_batch_and_service_warning_survive_into_the_model_visible_passage_metadata(self):
        names = ['A' * 2200, 'B' * 2200]
        empty = Mock()
        empty.json.return_value = {'sources': [], 'warnings': ['query budget reached']}
        with retrieval([response(), empty]):
            result = load_rule_data_dependency(DEPENDENCY, SimpleNamespace(documents=[document('PI', payee=names)]))
        self.assertEqual(result['retrieval_coverage']['empty_query_indexes'], [2])
        notice = result['passages'][0]['retrieval_notice']
        self.assertIn('覆盖仍有缺口', notice)
        self.assertIn('query budget reached', notice)
        self.assertIn('不等于其不在名单', notice)

    def test_second_batch_wrong_id_or_sha_discards_the_whole_dependency(self):
        task = SimpleNamespace(documents=[document('PI', payee=['A' * 2200, 'B' * 2200])])
        for wrong, message in ((response(sha='e' * 64), '版本不匹配'),
                               (response(doc_id='5f27ef56-1b3c-4a6f-9e20-b00a2619b2cc'), '未绑定')):
            with self.subTest(message=message), retrieval([response(), wrong]):
                with self.assertRaisesRegex(DependencyUnavailable, message):
                    load_rule_data_dependency(DEPENDENCY, task)

    def test_unpublished_source_never_triggers_retrieval(self):
        with retrieval(published=False) as (post, _), \
             patch('app.assistant_rag_catalog.trusted_shared_document', return_value=None):
            with self.assertRaisesRegex(DependencyUnavailable, '未发布'):
                load_rule_data_dependency(DEPENDENCY, SimpleNamespace(documents=[]))
        post.assert_not_called()

    def test_evidence_budget_never_cuts_a_quote_into_false_complete_text(self):
        first = response(text='A' * 11999)
        first.json.return_value['sources'].append({
            'document_id': DOCUMENT_ID, 'content_sha256': SHA, 'chunk_id': 'chunk-2', 'content': 'FULL SECOND QUOTE'})
        with retrieval([first]):
            result = load_rule_data_dependency(DEPENDENCY, SimpleNamespace(documents=[]))
        self.assertEqual(result['passages'][0]['text'], 'A' * 11999)
        self.assertEqual(len(result['passages']), 1)
        self.assertTrue(result['retrieval_coverage']['output_limited'])
        self.assertIn('未截断引用', result['passages'][0]['retrieval_notice'])


if __name__ == '__main__':
    unittest.main()
