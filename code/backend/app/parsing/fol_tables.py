"""授信函「Limit Allocation among Borrowers」表的原生坐标重建。

OCR 把这张三列表格摊成了散列文本（`p8b0 POS-Tianjin`、`p8b1 USD5,000,000`、
同一简称在不同纵向区段重复出现），列归属（哪个金额属于哪个借款人、属于哪个品种）
从文本块顺序里恢复不出来，模型只能挂待核实。这里改用 pdfplumber 的版面坐标：
表格三列在 x 上是分开的；借款人简称与它的金额在 y 上是居中对齐的；中间列每个品种块
只印一个额度，那个额度的位置就是品种块的起点。按这三条几何事实就能还原
facility_name / borrower_name / amount。
"""
import re

MONEY_TOKEN = re.compile(r"^(USD|CNY|RMB|HKD|EUR|JPY)\s*([\d,]+(?:\.\d+)?)$", re.I)
CURRENCY_TOKEN = re.compile(r"^(USD|CNY|RMB|HKD|EUR|JPY)$", re.I)
NUMBER_TOKEN = re.compile(r"^[\d,]+(?:\.\d+)?$")
# 最后一行的金额再往下 20pt 就不是表了（正文段落会横跨分栏）。
BLOCK_GAP = 20.0
# 词间空格：原件字的间距是 0，词间空一格约 2.5pt。
SPACE_GAP = 1.5
LINE_TOLERANCE = 3.0


def _columns(words):
    """从表头定位三列的左边界；页面上没有表头就返回 None。

    表头长这样（"Facility Amount" 被排成两行）：
        Facility Name | Facility      | Allocation among Borrowers
                      | Amount        |
    正文里也出现过 "Limit Allocation among Borrowers：" 这样的栏名行，所以不能用第一次
    出现的 "Allocation" 定位，必须认准和 "Borrowers" 同一行的那一个。
    """
    lines = _lines(words)
    header = next((line for _top, line in lines
                   if any(w["text"] == "Allocation" for w in line)
                   and any(w["text"] == "Borrowers" for w in line)), None)
    if header is None:
        return None
    alloc = next(w for w in header if w["text"] == "Allocation")
    # 品种额度列的列名 "Amount" 印在表头的第二行，紧跟在这行下面。
    amount = None
    for top, line in lines:
        if alloc["top"] + 2 < top < alloc["top"] + 20:
            amount = next((w for w in line if w["text"] == "Amount"), None)
            if amount is not None:
                break
    if amount is None or amount["x0"] >= alloc["x0"]:
        return None
    # 表头第二行（"Amount"）本身不是数据，从它下面一行开始读。
    return dict(top=max(alloc["top"], amount["top"]) + LINE_TOLERANCE,
                amount=amount["x0"], alloc=alloc["x0"])


def _lines(words):
    """把词按纵向行归并，返回 [(top, [words...])]。"""
    lines = []
    for word in sorted(words, key=lambda w: (round(w["top"], 1), w["x0"])):
        if lines and abs(word["top"] - lines[-1][0]) <= LINE_TOLERANCE:
            lines[-1][1].append(word)
        else:
            lines.append((word["top"], [word]))
    return lines


def _join(words):
    """按水平间隙拼词：字内断开的（`ABC`+`D`）接上，词间留一个空格。"""
    text = ""
    previous = None
    for word in sorted(words, key=lambda w: w["x0"]):
        if previous is not None and word["x0"] - previous["x1"] > SPACE_GAP:
            text += " "
        text += word["text"]
        previous = word
    return text.strip()


def _glue(words):
    return " ".join(_join(line) for _top, line in _lines(words) if _join(line))


def _amount_of(words):
    """一列里只有 `USD` 和 `60,000,000` 两个词时也要拼出金额与币种。"""
    currency = next((w["text"].upper() for w in words if CURRENCY_TOKEN.match(w["text"])), None)
    number = next((w["text"] for w in words if NUMBER_TOKEN.match(w["text"])), None)
    if currency is None or number is None:
        return None, None
    return number.replace(",", ""), currency


def _merge_money(words):
    """把被排版拆成两个词的金额接回去（`USD` + `10,000,000`）。"""
    merged = []
    skip = set()
    for index, word in enumerate(words):
        if index in skip:
            continue
        if CURRENCY_TOKEN.match(word["text"]) and index + 1 < len(words):
            following = words[index + 1]
            if (NUMBER_TOKEN.match(following["text"])
                    and abs(following["top"] - word["top"]) <= LINE_TOLERANCE
                    and following["x0"] - word["x1"] < SPACE_GAP + 2):
                merged.append(dict(word, text=word["text"] + following["text"], x1=following["x1"]))
                skip.add(index + 1)
                continue
        merged.append(word)
    return merged


def _amount_entries(amount_words):
    """中间列每个品种块只印一个额度（`USD` 与数字常分成两行）。

    这一列是整张表的结构骨架：一个额度 = 一个品种块，块名就印在这个额度所在的高度。
    """
    groups = []
    for top, line in _lines(amount_words):
        if groups and top - groups[-1]["last"] <= 16:
            groups[-1]["words"].extend(line)
            groups[-1]["last"] = top
        else:
            groups.append(dict(top=top, last=top, words=list(line)))
    entries = []
    for group in groups:
        amount, currency = _amount_of(group["words"])
        if amount is None and currency is None:
            continue
        entries.append(dict(top=group["top"], amount=amount, currency=currency))
    return entries


def _page_rows(words, columns, top, carry=None):
    """读一页的分配表；返回 (行, 本页最后一个品种块)。"""
    body = [w for w in words if w["top"] >= top]
    body = _merge_money(body)
    money = [w for w in body if MONEY_TOKEN.match(w["text"]) and w["x0"] >= columns["alloc"]]
    if len(money) < 2:
        return [], carry
    # 表格到最后一个金额行为止；下面的正文段落（"Subject to the Lender's consent…"）
    # 会横跨分栏，不能当借款人读进来。
    limit = max(w["top"] for w in money) + BLOCK_GAP
    body = [w for w in body if w["top"] <= limit]
    # 分配金额列是右对齐的，最左那个金额的 x0 就是它的左边界。
    money_x = min(w["x0"] for w in money)
    names = [w for w in body
             if columns["alloc"] - 3 <= w["x0"] < money_x - 4 and not MONEY_TOKEN.match(w["text"])]
    facility_words = [w for w in body if w["x0"] < columns["amount"] - 3]
    amount_words = [w for w in body if columns["amount"] - 3 <= w["x0"] < columns["alloc"] - 3]
    anchors = sorted(money, key=lambda w: w["top"])
    entries = _amount_entries(amount_words)
    blocks = []
    for index, entry in enumerate(entries):
        end = entries[index + 1]["top"] if index + 1 < len(entries) else float("inf")
        name = _glue([w for w in facility_words if entry["top"] - 2 <= w["top"] < end - 2])
        blocks.append(dict(top=entry["top"], name=name,
                           amount=entry["amount"], currency=entry["currency"]))
    # 借款人简称与它的金额纵向居中对齐；换行的简称（`Chongqing` / `ABCD`）两块碎片
    # 离同一个金额都比离别人的近，按"最近金额"归并最稳。
    assigned = {index: [] for index in range(len(anchors))}
    extras = {}
    for word in names:
        center = (word["top"] + word["bottom"]) / 2
        distance, index = min((abs(center - (anchor["top"] + anchor["bottom"]) / 2), position)
                              for position, anchor in enumerate(anchors))
        if distance <= 9:
            assigned[index].append(word)
        else:
            # 这一行的金额被 OCR 读坏了（`USD]0,000,000`），宁可空着也不猜数字。
            extras.setdefault(round(word["top"], 0), []).append(word)
    def owner(y):
        """某个纵坐标属于哪个品种块：块名印在块首，块一直延续到下一个品种。"""
        chosen = carry
        for block in blocks:
            if block["top"] <= y + 1:
                chosen = block
            else:
                break
        return chosen or {}

    rows = []
    for index, anchor in enumerate(anchors):
        name = _glue(assigned[index])
        if not name:
            continue
        block = owner(anchor["top"])
        match = MONEY_TOKEN.match(anchor["text"])
        rows.append(dict(borrower_short=name,
                         amount=match.group(2).replace(",", ""),
                         currency=match.group(1).upper(),
                         facility_name=block.get("name") or "",
                         facility_amount=block.get("amount"),
                         facility_currency=block.get("currency"),
                         top=anchor["top"]))
    for _key, group in sorted(extras.items()):
        name = _glue(group)
        if not name:
            continue
        first = min(w["top"] for w in group)
        block = owner(first)
        rows.append(dict(borrower_short=name, amount=None, currency=None,
                         facility_name=block.get("name") or "",
                         facility_amount=block.get("amount"),
                         facility_currency=block.get("currency"),
                         top=first, amount_unreadable=True))
    rows.sort(key=lambda row: row["top"])
    return rows, (blocks[-1] if blocks else carry)


def _key(text):
    return re.sub(r"[^0-9a-z]", "", (text or "").lower())


def _split_by_aliases(text, aliases):
    """用借款人清单里的原文简称把拼在一起的简称拆开（`POS-Tianjin POS-QD`）。

    拆不动就返回空列表：宁可留着原文挂待核实，也不硬切。
    """
    key = _key(text)
    if not key or not aliases:
        return []
    table = {_key(alias): alias for alias in aliases if alias}
    ordered = sorted(table, key=len, reverse=True)
    parts, index = [], 0
    while index < len(key):
        matched = next((candidate for candidate in ordered if key.startswith(candidate, index)), None)
        if matched is None:
            return []
        parts.append(table[matched])
        index += len(matched)
    return parts


def _combine(primary, secondary, name):
    """两截碎片合并成一家；金额取有的那一边。"""
    combined = dict(primary, borrower_short=name, borrower_unresolved=False)
    if not combined.get("amount") and secondary.get("amount"):
        combined.update(amount=secondary["amount"], currency=secondary.get("currency"))
        combined.pop("amount_unreadable", None)
    return combined


def _resolve_names(rows, aliases):
    """简称对齐：能认出来的用清单里的写法，两行粘在一起的按简称拆开。"""
    resolved = []
    for row in rows:
        parts = _split_by_aliases(row["borrower_short"], aliases)
        if len(parts) > 1:
            # 两行被并成一行（其中一行的金额被 OCR 读坏）：第一家拿这个金额，其余空着。
            for position, part in enumerate(parts):
                copy = dict(row, borrower_short=part)
                if position:
                    copy.update(amount=None, currency=None, amount_unreadable=True)
                resolved.append(copy)
            continue
        if parts:
            row = dict(row, borrower_short=parts[0])
        else:
            row = dict(row, borrower_unresolved=True)
        resolved.append(row)
    # 折行的名字碎片（`Chongqing` / `ABCD`）接回同一家：先试接上一行，再试接下一行。
    merged = []
    for row in resolved:
        previous = merged[-1] if merged else None
        if row.get("borrower_unresolved") and previous is not None:
            parts = _split_by_aliases("%s %s" % (previous["borrower_short"], row["borrower_short"]), aliases)
            if len(parts) == 1:
                merged[-1] = _combine(previous, row, parts[0])
                continue
        if row.get("borrower_unresolved"):
            merged.append(row)
            continue
        if previous is not None and previous.get("borrower_unresolved"):
            parts = _split_by_aliases("%s %s" % (previous["borrower_short"], row["borrower_short"]), aliases)
            if len(parts) == 1:
                merged[-1] = _combine(row, previous, parts[0])
                continue
        merged.append(row)
    return merged


def native_allocation_rows(path, aliases=None):
    """返回 {status, rows, pages, issues}；找不到表就 status=unavailable，不猜。"""
    import pdfplumber

    rows, pages = [], []
    columns = None
    top = 0.0
    mode = "idle"
    carry = None
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            if mode == "done":
                break
            words = page.extract_words()
            header = _columns(words)
            if header:
                columns = header
                top = header["top"]
                mode = "table"
            elif mode == "table":
                top = 0.0
            else:
                continue
            page_rows, carry = _page_rows(words, columns, top, carry)
            if not page_rows:
                if header is None:
                    mode = "done"
                continue
            rows.extend(page_rows)
            pages.append(page.page_number)
    if not rows:
        return dict(status="unavailable", method="pdfplumber_native_table", rows=[], pages=[],
                    issues=["ALLOCATION_TABLE_NOT_FOUND"])
    rows = _resolve_names(rows, aliases or [])
    issues = []
    if any(not row["facility_name"] for row in rows):
        issues.append("ALLOCATION_FACILITY_COLUMN_UNRESOLVED")
    if any(row.get("amount_unreadable") for row in rows):
        issues.append("ALLOCATION_AMOUNT_UNREADABLE")
    if any(row.get("borrower_unresolved") for row in rows):
        issues.append("ALLOCATION_BORROWER_UNRESOLVED")
    return dict(status="detected", method="pdfplumber_native_table", rows=rows,
                pages=sorted(set(pages)), issues=issues)
