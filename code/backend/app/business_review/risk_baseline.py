"""Shared display baseline; it never changes a business verdict or final AI risk."""
import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _catalog():
    source = Path(__file__).resolve().parents[4] / 'database/material/rule_risk_baseline.json'
    return json.loads(source.read_text(encoding='utf-8'))


def rule_risk_baseline(rule_id):
    catalog = _catalog()
    for level, group in catalog['levels'].items():
        if rule_id in group['rule_ids']:
            return {'level': level, 'reason': group['reason'], 'version': catalog['version']}
    return None
