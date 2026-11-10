"""Current provider catalog fixture and real adapter, no network/model calls."""
import copy
import unittest
from types import SimpleNamespace

from tests.test_pkulaw import payload, transport
from app.pkulaw import CURRENT_CONTRACT, PkulawError, PkulawSource


def current_tools():
    return [SimpleNamespace(name=name, input_schema=tool['inputSchema'], output_schema=tool['outputSchema'])
            for name, tool in CURRENT_CONTRACT['tools'].items()]


def current_record(**extra):
    return dict(gid='synthetic-current', law_title='合成法规', article_content='合成法条 😀\n保留原样。',
        article_number='1.0', article_label='第一条', doc_no='合成号', timeliness='现行有效', effectiveness='合成层级',
        issue_department='合成机关', issue_date='2026-01-01', implementation_date='2026-01-02', library='中央',
        citation='https://www.pkulaw.com/chl/synthetic-current.html', **extra)


class CurrentPkulawTests(unittest.IsolatedAsyncioTestCase):
    async def test_current_tool_uses_real_arguments_and_preserves_body_and_source(self):
        with transport(payload({'result': [current_record()]})) as client:
            client.list_tools.return_value = SimpleNamespace(tools=current_tools())
            result = await PkulawSource().retrieve_async(query='合成法规第一条', top_k=1)
            client.call_tool.assert_awaited_once_with('search_law_articles', {'query_text': '合成法规第一条', 'size': 5})
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['items'][0]['content'], current_record()['article_content'])
        self.assertEqual(result['items'][0]['source_url'], current_record()['citation'])
        self.assertEqual(result['items'][0]['metadata']['completeness'], 'article_excerpt')
        self.assertEqual(result['items'][0]['metadata']['article_label'], '第一条')

    async def test_empty_body_does_not_call_removed_get_article_or_invent_full_text(self):
        row = current_record(); row['article_content'] = ''
        with transport(payload({'result': [row]})) as client:
            client.list_tools.return_value = SimpleNamespace(tools=current_tools())
            result = await PkulawSource().retrieve_async(query='合成法规第一条')
        self.assertEqual(result['items'], [])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(client.call_tool.await_count, 1)

    async def test_changed_new_schema_is_rejected_before_query(self):
        listing = copy.deepcopy(current_tools()); listing[0].input_schema['required'] = ['unexpected']
        with transport() as client:
            client.list_tools.return_value = SimpleNamespace(tools=listing)
            with self.assertRaises(PkulawError):
                await PkulawSource().retrieve_async(query='合成查询')
            client.call_tool.assert_not_called()
