"""Offline section-2 extraction/SDK handoff; no OCR or model service calls."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page
from app.parsing.pipeline import ParsingPipeline, refresh_parse_result, resolve_parse_fields
from app.parsing.rule_fields import rule_field_catalog


class CommitmentTests(unittest.TestCase):
    def test_cross_page_candidates_reach_fixed_sdk_field_and_survive_refresh(self):
        # Deliberately nonstandard text: never replace source clauses by a template.
        excerpts = ["2. We confirm that: (a) synthetic first clause.",
                    "(b) synthetic continuation with its own qualification."]
        pages = [Page(i, 1000, 1000, b"png", [
            Block(f"p{i}b0", text, [.1, .2, .8, .4], .99, "offline")])
            for i, text in enumerate(excerpts, 1)]

        class OCR:
            def analyze(self, page):
                return page.blocks

        class Semantic:
            def extract(self, batch, type_code, specs, *, visual):
                self_spec = next(s for s in specs if s['key'] == 'commitment')
                if self_spec['data_type'] != 'text':
                    raise AssertionError('fixed commitment type changed')
                return [dict(key='commitment', value=p.blocks[0].text,
                    raw_value=p.blocks[0].text, block_ids=[p.blocks[0].id],
                    visual_state='clear') for p in batch]

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'drawdown.pdf'
            path.write_bytes(b'offline synthetic source')
            cfg = ParserSettings(_env_file=None, max_vision_pages_per_call=1,
                                 regional_retry_pages=0, visual_correction_fields=0)
            with patch('app.parsing.pipeline.prepare', return_value=pages):
                doc = ParsingPipeline(cfg, ocr=OCR(), semantic=Semantic()).parse_document(
                    path, 'drawdown.pdf', type_code='DRAWDOWN_INSTRUCTION')
        doc['doc_code'] = 'DD1'
        source = dict(documents=[doc], parse_run_id='offline')
        before = deepcopy(source)

        def runner(operation, payload):
            item = next(i for i in payload['items'] if i['id'] == 'DD1:commitment')
            self.assertEqual(item['definition']['data_type'], 'text')
            field = next(f for f in payload['documents'][0]['fields'] if f['key'] == 'commitment')
            evidence = [e for c in field['candidates'] for e in c['evidence']]
            self.assertEqual({e['page'] for e in evidence}, {1, 2})
            self.assertEqual({e['text'] for e in evidence}, set(excerpts))
            return dict(items=[dict(id='DD1:commitment', value='\n'.join(excerpts),
                value_origin='ai', verification_status='needs_review', confidence=None,
                reason='offline joined source clauses', reminder='scope remains explicit',
                evidence_refs=[dict(doc_code='DD1', **e) for e in evidence])], model_trace=[])

        output = resolve_parse_fields(source, runner)
        self.assertEqual(source, before)
        refreshed = refresh_parse_result(output)
        field = next(f for f in refreshed['documents'][0]['fields'] if f['key'] == 'commitment')
        self.assertEqual(field['value'], '\n'.join(excerpts))
        self.assertEqual({e['page'] for e in field['evidence_refs']}, {1, 2})
        self.assertEqual(refreshed['documents'][0]['rule_fields']['commitment']['value'], field['value'])
        self.assertEqual(sum(d['rule_field'] == 'commitment'
                             for d in rule_field_catalog('DRAWDOWN_INSTRUCTION')), 1)


if __name__ == '__main__':
    unittest.main()
