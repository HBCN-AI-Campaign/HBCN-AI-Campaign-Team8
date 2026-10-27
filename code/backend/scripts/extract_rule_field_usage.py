"""只读：从规则引擎源码提取 `(单据, 字段) → 消费它的规则 id`。

用途：判断哪些被标记字段是"真杠杆"（有规则消费）哪些是"惰性"（点了也不改变结论）。
背景与对表结果见 docs/business-review/第8套点检清单骨架-20261025.md §五。

口径（三条都必要，缺一会大面积漏）：
  1. `var = docs.first("T")` / `docs.all("T")` → 该变量上的 `.get("key")` 计入 T 的字段；
  2. **循环变量继承类型**：`for p in payments`、`for p in docs.all("T")` → p 同类型；
  3. 其它取字段写法：`(var or {}).get("key")`、`'key' [not] in var`、
     `_field_row(docs, "T", "key")`、`docs.locate("T", "key")`。

**已知局限（结论必须随此一起读）**：**动态派发抓不到**——例如
`for tcode, label, key in [("COMMERCIAL_ORDER", "订单日期", "date"), …]` 再
`docs.first(tcode)` + `doc.get(key)`，键名来自循环元组。因此
**"未扫到"只能读作"没有直接静态读取"，不等于"一定惰性"**。

用法：
    python -I scripts/extract_rule_field_usage.py <rules.py> <out.tsv>
"""
import re
import sys
from pathlib import Path

CELL = re.compile(r'^\s*id = "([A-Z0-9_]+)"', re.M)


def main() -> None:
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    text = src.read_text(encoding="utf-8")
    marks = [(m.start(), m.group(1)) for m in CELL.finditer(text)]
    rows: list[tuple[str, str, str]] = []
    for i, (pos, rid) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        block = text[pos:end]

        varmap: dict[str, str] = {}
        for var, _kind, tcode in re.findall(r'(\w+)\s*=\s*docs\.(first|all)\("(\w+)"\)', block):
            varmap[var] = tcode
        for loop_var, iterable in re.findall(r'for\s+(\w+)\s+in\s+(\w+)\s*:', block):
            if iterable in varmap:
                varmap[loop_var] = varmap[iterable]
        for loop_var, tcode in re.findall(r'for\s+(\w+)\s+in\s+docs\.all\("(\w+)"\)', block):
            varmap[loop_var] = tcode

        hits: set[tuple[str, str]] = set()
        hits.update(re.findall(r'_field_row\(docs,\s*"(\w+)",\s*"(\w+)"', block))
        hits.update(re.findall(r'docs\.locate\("(\w+)",\s*"(\w+)"\)', block))
        for key, var in re.findall(r'["\'](\w+)["\']\s+(?:not\s+)?in\s+(\w+)', block):
            if var in varmap:
                hits.add((varmap[var], key))
        for line in block.splitlines():
            for plain, wrapped, key in re.findall(
                r'(?:\((\w+)\s+or\s+\{\}\)|(?<![\w.])(\w+))\.get\("(\w+)"\)', line
            ):
                tcode = varmap.get(plain or wrapped)
                if tcode:
                    hits.add((tcode, key))

        for tcode, key in sorted(hits):
            rows.append((rid, tcode, key))

    lines = ["rule_id\tdoc_type\tfield_key"] + ["\t".join(r) for r in rows]
    lines += ["", "# 字段 → 规则 反查"]
    field_map: dict[tuple[str, str], set[str]] = {}
    for rid, tcode, key in rows:
        field_map.setdefault((tcode, key), set()).add(rid)
    for (tcode, key), rids in sorted(field_map.items()):
        lines.append(f"{tcode}.{key}\t{','.join(sorted(rids))}")
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"rules={len(marks)} pairs={len(rows)} fields={len(field_map)} -> {out}")


if __name__ == "__main__":
    main()