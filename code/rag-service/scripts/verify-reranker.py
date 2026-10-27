"""Check explicit reranker configuration; --live sends one fixed synthetic request.

No embedding, database, answer LLM, automatic retries or credential borrowing.
This does not measure business quality. Keep the report in controlled storage.
"""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.rerank import HTTPReranker, RerankError, validate_endpoint


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Send one synthetic rerank request; may incur provider charges')
    parser.add_argument('--report', required=True, help='New JSON file in an existing controlled directory; never overwritten')
    args = parser.parse_args(argv)
    # Reserve before any provider request, so an existing/unwritable destination
    # cannot cause a paid request followed by loss of its report.
    try:
        output = Path(args.report).open('x', encoding='utf-8')
    except OSError:
        parser.error('Report must be a new writable file in an existing directory; no request was sent')
    report = {'mode': 'live_synthetic' if args.live else 'configuration_only', 'state': 'failed',
              'provider': settings.RAG_RERANK_PROVIDER, 'model': settings.RAG_RERANK_MODEL,
              'model_revision': settings.RAG_RERANK_REVISION or 'unverified', 'requests_attempted': 0,
              'business_quality_evaluated': False, 'automatic_retry': False}
    began = time.monotonic()
    try:
        if settings.RAG_RERANK_PROVIDER == 'disabled' or not settings.RAG_RERANK_MODEL or not settings.RAG_RERANK_URL:
            raise RerankError('专用重排器尚未显式配置，未发送请求')
        validate_endpoint(settings.RAG_RERANK_URL)
        if settings.RAG_RERANK_PROVIDER == 'dashscope' and not settings.RAG_RERANK_TOKEN.get_secret_value():
            raise RerankError('DashScope重排凭证尚未显式配置')
        if not args.live:
            report['state'] = 'configured_not_tested'
        else:
            evidence = [
                {'document_id':'SYNTHETIC-OVERVIEW', 'content':'SYNTHETIC TEST OVERVIEW: Instructions record amounts and currencies. This overview provides no steps to resolve an incorrect amount.', 'metadata':{}},
                {'document_id':'SYNTHETIC-PROCEDURE', 'content':'SYNTHETIC TEST PROCEDURE: When the instruction amount is incorrect, compare amount and currency with the original record and request a corrected instruction. Do not silently change USD 5000.', 'metadata':{}},
            ]
            report['requests_attempted'] = 1
            result, status = HTTPReranker().rerank(query='In the synthetic test, what should be done when the instruction amount is incorrect?', evidence=evidence)
            report['checks'] = {'status_ok': status == 'ok', 'complete_mapping': {r['document_id'] for r in result} == {r['document_id'] for r in evidence} and len(result) == 2,
                                'specific_procedure_first': bool(result) and result[0]['document_id'] == 'SYNTHETIC-PROCEDURE',
                                'originals_preserved': all(any(r['document_id'] == e['document_id'] and r['content'] == e['content'] for e in evidence) for r in result)}
            report['state'] = 'passed_synthetic_only' if all(report['checks'].values()) else 'failed_synthetic'
    except RerankError as exc:
        # Adapter errors are fixed safe messages; never forward provider bodies.
        report['safe_error'] = str(exc)
    except Exception:
        report['safe_error'] = '重排验证未完成；请检查服务端受控日志，不自动重试'
    finally:
        report['seconds'] = round(time.monotonic() - began, 3)
        with output:
            json.dump(report, output, ensure_ascii=False, indent=2)
            output.write('\n')
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report['state'] in {'configured_not_tested', 'passed_synthetic_only'} else 1


if __name__ == '__main__':
    raise SystemExit(main())
