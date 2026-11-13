"""Explicit paid, tiny SDK probe. No OCR, case writes or real business materials.

Run only when authorized: python scripts/probe_review_model_selection.py --model glm-5.3
Reads the existing backend environment; never prints tokens/keys.
"""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.assistant_business import run_business_analysis

parser = argparse.ArgumentParser()
parser.add_argument('--model', required=True,
    choices=['deepseek-v4.1-flash', 'glm-5.3', 'qwen3.8-flash'])
args = parser.parse_args()
started = time.perf_counter()
result = run_business_analysis('rule_review', {
    'task_id': 'synthetic-model-selection-probe', 'task_version': '1',
    'documents': [], 'items': [{
        'id': 'PROBE', 'definition': '这是隔离的模型连通测试，无业务文件，请返回not_applicable并简述这是连通测试。',
        'rule_result': {'rule_id': 'PROBE', 'source_definition': {'description': '模型连通测试，无真实案件'}},
    }],
}, model=args.model)
trace = result.get('model_trace') or []
print(json.dumps({'requested_model': args.model,
    'seconds': round(time.perf_counter() - started, 3),
    'error': result.get('error'),
    'items': [{key: row.get(key) for key in ('id', 'status', 'reason')} for row in result.get('items', [])],
    'receipts': [{key: row.get(key) for key in ('model', 'operation', 'runtime_event', 'tokens', 'cost_usd', 'code')
                 if row.get(key) is not None} for row in trace]}, ensure_ascii=False))
