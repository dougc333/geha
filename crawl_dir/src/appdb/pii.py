"""Find and mask personal information in text.

Pattern matching only. It catches numbers with a fixed shape (SSN, card, phone, email) and
values that follow a label ("Member ID: ..."). It does NOT catch a bare name, a street address
in a sentence, or anything inside a picture or PDF. Labels decide who sees a document; this
masking is the second line of defense.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from typing import Any, Callable

_START, _END = r"(?<![\w.\-/])", r"(?![\w\-/])"
_DATE = r"(?:\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{4}-\d{2}-\d{2}|[A-Za-z]{3,9}\.? \d{1,2},? \d{4})"
_SEP = r"\s*(?::|#|=|\bis\b|-|\|)?\s*"


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _is_card(match: re.Match[str]) -> bool:
    digits = re.sub(r"\D", "", match.group("value"))
    return 13 <= len(digits) <= 19 and len(set(digits)) > 1 and _luhn(digits)


def _has_digit(match: re.Match[str]) -> bool:
    return any(char.isdigit() for char in match.group("value"))


# (kind, pattern with a <value> group, extra check). Labeled values run first.
RULES: tuple[tuple[str, re.Pattern[str], Callable[[re.Match[str]], bool] | None], ...] = (
    ("ssn", re.compile(rf"\b(?:ssn|social security (?:number|no\.?|#)){_SEP}(?P<value>\d{{3}}[- ]?\d{{2}}[- ]?\d{{4}})\b", re.I), None),
    ("date_of_birth", re.compile(rf"\b(?:date of birth|birth ?date|dob|d\.o\.b\.?){_SEP}(?P<value>{_DATE})", re.I), None),
    ("medical_record", re.compile(r"\b(?:mrn|medical record (?:number|no\.?|#))\s*[:#=]?\s*(?P<value>[A-Z0-9][A-Z0-9\-]{4,})\b", re.I), _has_digit),
    ("member_id", re.compile(r"\b(?:member|subscriber|enrollee|patient|insured|medicare|medicaid|policy ?holder)(?:'s)? (?:id|identification|number|no\.?)(?: (?:number|no\.?))?\s*[:#=]?\s*(?P<value>[A-Z0-9][A-Z0-9\-]{4,})\b", re.I), _has_digit),
    ("name", re.compile(r"\b(?i:(?:patient|member|subscriber|enrollee|insured)(?:'s)? name)\s*[:=]\s*(?P<value>[A-Z][\w'.\-]+(?:,? [A-Z][\w'.\-]*){1,3})"), None),
    ("ssn", re.compile(rf"{_START}(?P<value>(?!000|666|9\d\d)\d{{3}}-(?!00)\d{{2}}-(?!0000)\d{{4}}){_END}"), None),
    ("card", re.compile(rf"{_START}(?P<value>(?:[3-6]|2[2-7])\d(?:[ -]?\d){{11,17}}){_END}"), _is_card),
    ("email", re.compile(r"(?<![\w.+\-])(?P<value>[\w.+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)"), None),
    ("phone", re.compile(rf"(?<![\w.\-/])(?P<value>(?:\+?1[ .\-]?)?(?:\([2-9]\d{{2}}\) ?|[2-9]\d{{2}}[ .\-])\d{{3}}[ .\-]\d{{4}}){_END}"), None),
)

RULES_VERSION = hashlib.sha256("\n".join(f"{kind} {pattern.pattern}" for kind, pattern, _ in RULES).encode()).hexdigest()[:12]

# Phone and email are common in public documents (help lines), so on their own they do not
# suggest that a document is about a person.
PERSONAL_KINDS = frozenset(kind for kind, _, _ in RULES) - {"phone", "email"}

# Identifiers the app needs intact. They hold no document text.
_KEEP = frozenset({
    "id", "run", "run_id", "chunk_id", "document_id", "sha256", "sha256_short", "rel_path", "file_name",
    "file_a", "file_b", "pair_id", "cluster_id", "canonical", "canonical_of", "members",
    "computed_at", "created_at", "updated_at", "generated_at",
})


def mask(text: str) -> tuple[str, Counter[str]]:
    """Return the text with each finding replaced by ``[kind removed]``, and the counts."""
    counts: Counter[str] = Counter()
    for kind, pattern, check in RULES:
        def replace(match: re.Match[str], kind: str = kind, check: Any = check) -> str:
            if check and not check(match):
                return match.group(0)
            counts[kind] += 1
            start, end = match.start("value") - match.start(), match.end("value") - match.start()
            whole = match.group(0)
            return f"{whole[:start]}[{kind.replace('_', ' ')} removed]{whole[end:]}"

        text = pattern.sub(replace, text)
    return text, counts


def mask_json(value: Any) -> Any:
    """Mask every string in a JSON value except identifiers."""
    if isinstance(value, str):
        return mask(value)[0]
    if isinstance(value, list):
        return [mask_json(item) for item in value]
    if isinstance(value, dict):
        return {key: item if key in _KEEP else mask_json(item) for key, item in value.items()}
    return value


def mask_corpus_json(value: Any, is_public: Callable[[str], bool]) -> Any:
    """Mask the parts of a raw-corpus report that quote documents or hold typed notes.

    ``is_public`` takes a path under raw/. A pair is left alone only if both files are public.
    """
    if isinstance(value, list):
        return [mask_corpus_json(item, is_public) for item in value]
    if isinstance(value, dict):
        if "file_a" in value and "file_b" in value:
            both = is_public(str(value["file_a"])) and is_public(str(value["file_b"]))
            return value if both else mask_json(value)
        return {
            key: mask_json(item) if key == "decisions" else mask_corpus_json(item, is_public)
            for key, item in value.items()
        }
    return value
