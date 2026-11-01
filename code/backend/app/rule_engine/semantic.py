"""Format comparisons only; semantic decisions use the existing C1 pipeline."""
import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Comparison:
    equal: bool
    method: str
    deterministic: bool = True


def normalize_text(value):
    text = unicodedata.normalize("NFKC", str(value)).upper()
    return re.sub(r"[\s\-—–_/\\.,，。:：;；'\"‘’“”()（）\[\]【】]+", "", text)


def sem_equal(a, b, *, kind):
    if a in (None, "") or b in (None, ""):
        return Comparison(False, "unknown")
    # Preserve every letter/digit in identifiers, including prefixes. Names and
    # goods are only exact format matches here; no substring or suffix removal.
    if normalize_text(a) == normalize_text(b):
        return Comparison(True, "normalized")
    return Comparison(False, "normalized" if kind == "doc_no" else "unknown")
