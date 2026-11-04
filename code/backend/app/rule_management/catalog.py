"""Read the current registered numbered definitions, not material instances."""
import ast
import hashlib
import inspect
import json
import re
from pathlib import Path

from ..parsing.registry import TYPE_LABELS
from ..parsing.rule_fields import rule_field_catalog


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def field_catalog():
    return [{"document_type": code, "document_label": TYPE_LABELS.get(code, code),
             "field_key": item["rule_field"], "field_label": item["aliases"][0] or item["rule_field"]}
            for code, rows in rule_field_catalog().items() for item in rows]


def initial_catalog():
    # Import registers only deterministic Python classes; no task/SQL/model call.
    from ..rule_engine import runner  # noqa: F401
    from ..rule_engine.base import RULES
    from ..business_review.c1_rule_review import _source_rule
    from ..business_review.c1_workflow import RULE_PROPOSITIONS
    from ..business_review.risk_baseline import rule_risk_baseline

    known = {(row["document_type"], row["field_key"]) for row in field_catalog()}
    context_ids = {"R06S02": "DRAWDOWN_VS_FACILITY_LETTER__FACILITY",
                   "R12S02": "DRAWDOWN_VS_FACILITY_LETTER__PURPOSE",
                   "R24S01": "SUPPORTING__GOODS_OR_SERVICE",
                   "R24S05": "SUPPORTING__PURPOSE_COVERAGE",
                   "R24S08": "SUPPORTING__GOODS_FOL_PURPOSE"}
    result, source_files = [], {}
    for rule in RULES:
        if not rule.id.startswith("R") or not rule.rule_no or not rule.sub_no:
            continue
        source = _source_rule(rule.id)
        definition = source["source_definition"]
        sub = definition["sub_rules"][0]
        file = Path(inspect.getfile(type(rule)))
        if file not in source_files:
            text = file.read_text(encoding="utf-8")
            source_files[file] = (text.splitlines(keepends=True), {
                node.name: node for node in ast.parse(text).body if isinstance(node, ast.ClassDef)})
        lines, classes = source_files[file]
        class_node = classes[type(rule).__name__]
        start = min([class_node.lineno, *[item.lineno for item in class_node.decorator_list]])
        source_code = "".join(lines[start - 1:class_node.end_lineno])
        # Only explicit docs.locate(TYPE, KEY) references; no semantic guessing.
        references = set()
        for node in ast.walk(class_node):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "docs"
                    and node.func.attr == "locate" and len(node.args) >= 2
                    and all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in node.args[:2])):
                references.add(tuple(a.value for a in node.args[:2]))
        # The source's explicit TYPE.field syntax is also a declared reference.
        # Unqualified prose and aliases are deliberately not expanded by guess.
        references.update(re.findall(r"\b([A-Z][A-Z_]+)\.([a-z][a-z0-9_]*)\b",
                                     str(sub.get("logic") or "")))
        valid = sorted(references & known)
        baseline = rule_risk_baseline(rule.id) or {}
        prompt = "\n".join(str(sub.get(key) or "") for key in ("logic", "note", "manual_note")).strip()
        if rule.id in context_ids:
            prompt += "\n" + RULE_PROPOSITIONS[context_ids[rule.id]][1]
        result.append(dict(rule_id=rule.id, rule_no=rule.rule_no, sub_no=rule.sub_no,
            title=rule.name, category=definition.get("category", ""),
            description=sub.get("note") or rule.name, ai_prompt=prompt,
            dependencies=[dict(document_type=t, field_key=k) for t, k in valid],
            dependency_note="仅列代码 docs.locate 与原规则 TYPE.field 的明确引用，不代表全部语义/运行依赖；可按固定字段目录补充。",
            unresolved_references=[dict(document_type=t, field_key=k) for t, k in sorted(references-known)],
            importance=baseline.get("level") or "medium", enabled=True,
            execution_kind="existing_code_then_sdk",
            deterministic_notice="已有代码计算及原判保留；编辑只影响后续显式审核的 AI 检查说明，不修改计算函数。",
            source_mapping=source, implementation=dict(file="app/rule_engine/" + file.name,
                class_name=type(rule).__name__, sha256=hashlib.sha256(source_code.encode()).hexdigest(),
                code=source_code)))
    ids = [row["rule_id"] for row in result]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Registered numbered definitions must be nonempty and unique")
    return sorted(result, key=lambda row: (row["rule_no"], row["sub_no"]))
