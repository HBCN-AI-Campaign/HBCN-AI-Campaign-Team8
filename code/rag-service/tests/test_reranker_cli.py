import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import Mock, patch

from pydantic import SecretStr
from app.config import settings
from app.rerank import RerankError

spec=importlib.util.spec_from_file_location('verify_reranker',Path(__file__).resolve().parents[1]/'scripts/verify-reranker.py')
cli=importlib.util.module_from_spec(spec);spec.loader.exec_module(cli)


class RerankerCliTests(unittest.TestCase):
    def test_configuration_only_does_not_call_network_or_borrow_token(self):
        with tempfile.TemporaryDirectory() as folder,patch.multiple(settings,RAG_RERANK_PROVIDER='dashscope',RAG_RERANK_MODEL='test-model',RAG_RERANK_URL='http://127.0.0.1/rerank',RAG_RERANK_TOKEN=SecretStr('explicit-token')),patch.object(cli,'HTTPReranker') as factory,redirect_stdout(io.StringIO()):
            target=Path(folder)/'new.json';self.assertEqual(cli.main(['--report',str(target)]),0)
            self.assertEqual(json.loads(target.read_text(encoding='utf-8'))['state'],'configured_not_tested');factory.assert_not_called()

    def test_existing_report_refuses_before_any_provider_call(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(cli,'HTTPReranker') as factory,redirect_stderr(io.StringIO()):
            target=Path(folder)/'old.json';target.write_text('preserve')
            with self.assertRaises(SystemExit):cli.main(['--live','--report',str(target)])
            self.assertEqual(target.read_text(),'preserve');factory.assert_not_called()

    def test_live_calls_once_maps_originals_and_never_labels_business_quality(self):
        ranker=Mock();ranker.rerank.side_effect=lambda **kw:(list(reversed(kw['evidence'])),'ok')
        with tempfile.TemporaryDirectory() as folder,patch.multiple(settings,RAG_RERANK_PROVIDER='dashscope',RAG_RERANK_MODEL='test-model',RAG_RERANK_URL='http://127.0.0.1/rerank',RAG_RERANK_TOKEN=SecretStr('secret-not-in-report')),patch.object(cli,'HTTPReranker',return_value=ranker),redirect_stdout(io.StringIO()):
            target=Path(folder)/'new.json';self.assertEqual(cli.main(['--live','--report',str(target)]),0)
            value=json.loads(target.read_text(encoding='utf-8'));self.assertEqual(ranker.rerank.call_count,1)
            self.assertEqual(value['state'],'passed_synthetic_only');self.assertFalse(value['business_quality_evaluated'])
            self.assertNotIn('secret-not-in-report',target.read_text(encoding='utf-8'))

    def test_provider_failure_is_recorded_without_retry_and_disabled_does_not_call(self):
        for provider in ('disabled','dashscope'):
            ranker=Mock();ranker.rerank.side_effect=RerankError('专用重排服务暂不可用（HTTP 403）')
            with self.subTest(provider=provider),tempfile.TemporaryDirectory() as folder,patch.multiple(settings,RAG_RERANK_PROVIDER=provider,RAG_RERANK_MODEL='test-model',RAG_RERANK_URL='http://127.0.0.1/rerank',RAG_RERANK_TOKEN=SecretStr('secret')),patch.object(cli,'HTTPReranker',return_value=ranker),redirect_stdout(io.StringIO()):
                target=Path(folder)/'new.json';self.assertEqual(cli.main(['--live','--report',str(target)]),1)
                self.assertEqual(ranker.rerank.call_count,0 if provider=='disabled' else 1)
                self.assertEqual(json.loads(target.read_text(encoding='utf-8'))['state'],'failed')
