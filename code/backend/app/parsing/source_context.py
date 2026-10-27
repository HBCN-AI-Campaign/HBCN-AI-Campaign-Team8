"""Read-only workbook references, separate from extracted document facts."""
import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _sources():
    path = Path(__file__).resolve().parents[4] / 'database/material/field_source_context.json'
    return json.loads(path.read_text(encoding='utf-8'))['documents']


def field_source_context(type_code):
    return {
        'scope': '字段目录及识别参考的原始单元格，不是本次单据事实或待填值。'
                 '保留空白、缺失/mask备注及字段含义冲突，结合当前原件自主分析；'
                 '不据此自动填值、改缺失分类或作批准闸门，不将国家当作公司。',
        'references': deepcopy(_sources().get(type_code, [])),
    }
