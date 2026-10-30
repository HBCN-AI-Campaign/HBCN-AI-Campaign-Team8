"""金额大写折算：把「大写金额」还原成数字，用来和小写金额互相核对。

业务口径（肖瑶 2026-10-29）：大写金额栏通常跨好几块文本，OCR 会把 three 读成
tnree、把 five 读成 flve 这类单字错。只要按语义折算出来的金额与数字金额一致，
就应当**直接落表**，不必再让人逐字核对，但要留一条提醒说明做过 OCR 纠字。

这个模块只回答两个问题：
1. 这段大写文本折算出多少钱（阿拉伯数字，Decimal）；
2. 为了折算成功，动过哪些词（原文 → 纠正后），供回执留痕。

它**不参与取值**：大写文本永远来自原件，绝不按数字金额反向拼一段大写出来。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
import unicodedata

# ---------------------------------------------------------------------------
# 英文数字词表
# ---------------------------------------------------------------------------
_EN_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_EN_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_EN_SCALES = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9}

# 币种/单位/虚词：不参与数值累加，但属于"合法词"，不触发纠字。
_EN_FILLER = {
    "and", "only", "say", "says", "total", "the", "sum", "of", "in", "amount",
    "renminbi", "rmb", "cny", "yuan", "yuans", "dollar", "dollars", "usd", "eur",
    "euro", "euros", "hkd", "jpy", "yen", "cents", "cent", "fen", "fens",
    "jiao", "jiaos", "point", "exactly", "legally", "currency", "united", "states",
}
_EN_CURRENCY = {"renminbi", "rmb", "cny", "yuan", "yuans", "dollar", "dollars",
                "usd", "eur", "euro", "euros", "hkd", "jpy", "yen"}
_EN_FRACTION_UNIT = {"fen": 1, "fens": 1, "cent": 1, "cents": 1, "jiao": 10, "jiaos": 10}

_EN_VOCAB = set(_EN_ONES) | set(_EN_TENS) | set(_EN_SCALES) | _EN_FILLER

# 中文大写
_CN_DIGITS = {"零": 0, "〇": 0, "壹": 1, "贰": 2, "叁": 3, "肆": 4, "伍": 5,
              "陆": 6, "柒": 7, "捌": 8, "玖": 9,
              # 小写汉字也认，方便人工改写过的材料
              "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9, "两": 2}
_CN_UNITS = {"拾": 10, "十": 10, "佰": 100, "百": 100, "仟": 1000, "千": 1000}
_CN_SECTIONS = {"万": 10 ** 4, "亿": 10 ** 8}


def _edit_distance_at_most_one(left: str, right: str) -> bool:
    """Damerau-Levenshtein 距离是否为 1（只判一，够用即可）。"""
    if left == right:
        return False
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        diff = [i for i in range(len(left)) if left[i] != right[i]]
        if len(diff) == 1:
            return True
        # 相邻两字互换：tnree→three 这类偶发情况
        if len(diff) == 2 and diff[1] == diff[0] + 1:
            i, j = diff
            return left[i] == right[j] and left[j] == right[i]
        return False
    short, long = (left, right) if len(left) < len(right) else (right, left)
    i = j = 0
    skipped = False
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
            continue
        if skipped:
            return False
        skipped = True
        j += 1
    return True


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in re.findall(r"[A-Za-z]+", text)]


_NUMERIC_WORDS = set(_EN_ONES) | set(_EN_TENS) | set(_EN_SCALES)


def _repair(tokens: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """把词表外的英文词按编辑距离 1 纠正成数字词。

    三个约束缺一不可，否则会把结尾的散文一并改坏（实测 "Sent in Renminbi"
    里的 sent 会被改成 cent）：
    1. 只往**数字词/角分词**上纠，不往币种词、虚词上纠；
    2. 必须在数字上下文里（前一个词是数字词，或 "…and" 之后，或后接 hundred 之类）；
    3. 出现过角/分单位之后就停手——后面是"…Sent in Renminbi Yuan"这类收尾话。
    """
    fixed: list[str] = []
    corrections: list[tuple[str, str]] = []
    seen_number = False
    after_fraction = False
    for index, token in enumerate(tokens):
        if token in _EN_FRACTION_UNIT:
            after_fraction = True
        if token in _NUMERIC_WORDS:
            seen_number = True
        candidate = (token not in _EN_VOCAB and len(token) >= 3 and not after_fraction)
        if candidate:
            previous = tokens[index - 1] if index else ""
            following = tokens[index + 1] if index + 1 < len(tokens) else ""
            in_context = (previous in _NUMERIC_WORDS
                          or (previous == "and" and seen_number)
                          or following in _NUMERIC_WORDS)
            candidate = in_context
        if candidate:
            matches = [word for word in _NUMERIC_WORDS | set(_EN_FRACTION_UNIT)
                       if _edit_distance_at_most_one(token, word)]
            if len(matches) == 1:
                corrections.append((token, matches[0]))
                fixed.append(matches[0])
                continue
        fixed.append(token)
    return fixed, corrections


def _parse_english(text: str) -> tuple[Decimal | None, list[tuple[str, str]]]:
    tokens, corrections = _repair(_tokens(text))
    total = 0
    current = 0
    fraction: int | None = None
    seen = False
    for token in tokens:
        if token in _EN_FRACTION_UNIT:
            multiplier = _EN_FRACTION_UNIT[token]
            fraction = (fraction or 0) + current * multiplier
            current = 0
            seen = True
            continue
        if token in _EN_CURRENCY:
            total += current
            current = 0
            continue
        if token in _EN_FILLER:
            continue
        if token in _EN_SCALES:
            scale = _EN_SCALES[token]
            current = (current or 1) * scale
            if scale >= 1000:
                total += current
                current = 0
            seen = True
            continue
        number = _EN_ONES.get(token, _EN_TENS.get(token))
        if number is None:
            continue
        current += number
        seen = True
    if not seen:
        return None, corrections
    total += current
    value = Decimal(total)
    if fraction:
        value += Decimal(fraction) / Decimal(100)
    return value, corrections


def _parse_chinese(text: str) -> Decimal | None:
    normalised = unicodedata.normalize("NFKC", text)
    normalised = re.sub(
        r"[^零〇壹贰叁肆伍陆柒捌玖一二三四五六七八九两拾十佰百仟千万亿亿元圆角分整正]",
        "", normalised)
    if not any(char in _CN_DIGITS for char in normalised):
        return None
    total = 0
    section = 0
    digit = 0
    jiao = 0
    fen = 0
    stage = "int"
    for char in normalised:
        if char in _CN_DIGITS:
            digit = _CN_DIGITS[char]
            continue
        if char in _CN_UNITS:
            section += (digit or 1) * _CN_UNITS[char]
            digit = 0
            continue
        if char in _CN_SECTIONS:
            total += (section + digit) * _CN_SECTIONS[char]
            section = 0
            digit = 0
            continue
        if char in {"元", "圆"}:
            total += section + digit
            section = 0
            digit = 0
            stage = "jiao"
            continue
        if char == "角":
            jiao = section + digit
            section = 0
            digit = 0
            stage = "fen"
            continue
        if char == "分":
            fen = section + digit
            section = 0
            digit = 0
            stage = "end"
            continue
        if char in {"整", "正"}:
            break
    remainder = section + digit
    if stage == "int":
        total += remainder
    elif stage == "jiao":
        jiao = remainder
    elif stage == "fen":
        fen = remainder
    return Decimal(total) + Decimal(jiao) / Decimal(10) + Decimal(fen) / Decimal(100)


def parse_amount_in_words(text) -> dict:
    """折算大写金额。

    返回 ``{"value": Decimal|None, "corrections": [(原文, 纠正后)]}``；
    折不出来时 ``value`` 为 None，调用方应保持原判定、不得据此改值。
    """
    if not isinstance(text, str) or not text.strip():
        return {"value": None, "corrections": []}
    if any(char in _CN_DIGITS or char in _CN_UNITS for char in text):
        return {"value": _parse_chinese(text), "corrections": []}
    value, corrections = _parse_english(text)
    return {"value": value, "corrections": corrections}


def _match_case(original: str, fixed: str) -> str:
    """回写时保持原件的大小写习惯：FLVE→FIVE，Tnree→Three。"""
    if original.isupper():
        return fixed.upper()
    if original[:1].isupper():
        return fixed[:1].upper() + fixed[1:]
    return fixed


def correct_amount_words_text(text: str, corrections: list[tuple[str, str]]) -> str:
    """把纠正过的数字词回写到原文，只动命中的那几个词，其它字符原样保留。"""
    if not corrections:
        return text
    result = text
    for original, fixed in corrections:
        result = re.sub(rf"\b{re.escape(original)}\b", _match_case(original, fixed), result, flags=re.I)
    return result


def amount_matches(words_value, amount_value) -> bool | None:
    """大写折算值与小写金额是否一致（按分比较，容忍浮点写法差异）。"""
    try:
        words = Decimal(str(words_value))
        amount = Decimal(str(amount_value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return words.quantize(Decimal("0.01")) == amount.quantize(Decimal("0.01"))
