"""Per-column profiling. Pure, read-only and deterministic: the same cells always give the same
`ColumnProfile` (no clocks, randomness, locale or platform-dependent behaviour).

Thresholds here are implementation baselines, not decided specification (Blueprint V2 section 16,
items 4 and 5): the 0.8 dominance threshold, the 3-value minimum and the null-token vocabulary
are provisional and exist only so profiling can report *candidates*. Nothing here decides what is
wrong; a null-token candidate is never counted as missing.
"""

from __future__ import annotations

import calendar
import math
import re
import statistics
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime

from insightos.ingestion.table import Cell
from insightos.profiling.models import (
    ColumnProfile,
    DatePatternCount,
    NullTokenCandidate,
    NumericStats,
    SemanticType,
    ValueCount,
)

DOMINANCE_THRESHOLD = 0.8
MIN_VALUES_FOR_TYPE = 3
TOP_VALUES = 10
EXAMPLE_ROWS = 5

# Provisional vocabulary of literals that *might* mean "no value". "unknown" is included only as
# a flag: it is never treated as missing automatically (Blueprint V2 sections 7.2 and 8.3).
NULL_TOKEN_VOCABULARY = frozenset(
    {"null", "none", "nan", "n/a", "na", "nil", "-", "--", "?", "missing", "unknown", "undefined"}
    | {"#n/a"}
)

_INT = re.compile(r"[+-]?\d+", re.ASCII)
_LEADING_ZERO = re.compile(r"[+-]?0\d+", re.ASCII)
_DECIMAL = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?|[+-]?\d+[eE][+-]?\d+", re.ASCII)
_GROUPED = re.compile(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", re.ASCII)
_BOOLEAN = frozenset({"true", "false", "yes", "no"})
_MONTHS = {
    name: number
    for number, name in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
    )
}

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_ISO_DATETIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?", re.ASCII
)
_SLASH_YMD = re.compile(r"\d{4}/\d{2}/\d{2}", re.ASCII)
_SLASH_NN = re.compile(r"\d{1,2}/\d{1,2}/\d{4}", re.ASCII)
_DASH_NN = re.compile(r"\d{1,2}-\d{1,2}-\d{4}", re.ASCII)
_DMY_MON = re.compile(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})", re.ASCII)


def _valid_ymd(text: str, sep: str) -> bool:
    year, month, day = (int(part) for part in text.split(sep))
    return (
        1 <= month <= 12 and 1 <= year <= 9999 and 1 <= day <= calendar.monthrange(year, month)[1]
    )


def _valid_iso_datetime(text: str) -> bool:
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _valid_dmy_mon(text: str) -> bool:
    match = _DMY_MON.fullmatch(text)
    if match is None:
        return False
    month = _MONTHS.get(match.group(2).lower())
    year, day = int(match.group(3)), int(match.group(1))
    return (
        month is not None and 1 <= year <= 9999 and 1 <= day <= calendar.monthrange(year, month)[1]
    )


# (shape name, regex, validity check or None when the shape is ambiguous)
_DATE_SHAPES: tuple[tuple[str, re.Pattern[str], Callable[[str], bool] | None], ...] = (
    ("YYYY-MM-DD", _ISO_DATE, lambda t: _valid_ymd(t, "-")),
    ("ISO-8601 datetime", _ISO_DATETIME, _valid_iso_datetime),
    ("YYYY/MM/DD", _SLASH_YMD, lambda t: _valid_ymd(t, "/")),
    ("NN/NN/YYYY", _SLASH_NN, None),  # day/month order is ambiguous: reported, not resolved
    ("NN-NN-YYYY", _DASH_NN, None),
    ("DD-Mon-YYYY", _DMY_MON, _valid_dmy_mon),
)

_CLASS_ORDER = (
    "leading_zero_digits",
    "integer",
    "decimal",
    "grouped_number",
    "boolean",
    "date",
    "text",
)


def _date_shape(text: str) -> tuple[str, bool | None] | None:
    for name, pattern, check in _DATE_SHAPES:
        if pattern.fullmatch(text):
            return name, (check(text) if check is not None else None)
    return None


def classify(text: str) -> str:
    """Shape class of a non-blank value (already stripped)."""
    if _LEADING_ZERO.fullmatch(text):
        return "leading_zero_digits"
    if _INT.fullmatch(text):
        return "integer"
    if _DECIMAL.fullmatch(text):
        return "decimal"
    if _GROUPED.fullmatch(text):
        return "grouped_number"
    if text.lower() in _BOOLEAN:
        return "boolean"
    if _date_shape(text) is not None:
        return "date"
    return "text"


def _case_bucket(text: str) -> str:
    if not any(ch.isalpha() for ch in text):
        return "no_letters"
    if text.isupper():
        return "all_upper"
    if text.islower():
        return "all_lower"
    words = [w for w in text.split() if any(ch.isalpha() for ch in w)]
    if words and all(w[:1].isupper() and w[1:].islower() for w in words):
        return "capitalized"
    return "mixed_case"


def _semantic_type(
    class_counts: dict[str, int], blank_free: int
) -> tuple[SemanticType, float | None]:
    if blank_free == 0:
        return "empty", None
    if blank_free < MIN_VALUES_FOR_TYPE:
        return "insufficient_data", None
    shares = {
        "numeric": (class_counts.get("integer", 0) + class_counts.get("decimal", 0)) / blank_free,
        "boolean": class_counts.get("boolean", 0) / blank_free,
        "date": class_counts.get("date", 0) / blank_free,
        "leading_zero_digits": class_counts.get("leading_zero_digits", 0) / blank_free,
        "grouped_number": class_counts.get("grouped_number", 0) / blank_free,
        "text": class_counts.get("text", 0) / blank_free,
    }
    best = max(shares, key=lambda k: (shares[k], -list(shares).index(k)))  # ties: fixed order
    share = shares[best]
    if share < DOMINANCE_THRESHOLD:
        return "mixed", share
    if best == "numeric":
        return ("decimal" if class_counts.get("decimal", 0) else "integer"), share
    if best == "leading_zero_digits":
        return "identifier_like", share
    if best in ("grouped_number", "text"):
        return "text", share
    return ("boolean" if best == "boolean" else "date"), share


def profile_column(
    index: int,
    name: str,
    original_header: str | None,
    cells: Sequence[Cell],
    native_type_counts: dict[str, int] | None = None,
    unresolved_formula_count: int = 0,
) -> ColumnProfile:
    absent = empty = whitespace_only = 0
    present: list[tuple[int, str]] = []  # (row id, value) for present, non-empty values
    for row_id, cell in enumerate(cells):
        if cell is None:
            absent += 1
        elif cell == "":
            empty += 1
        else:
            present.append((row_id, cell))
            if cell.strip() == "":
                whitespace_only += 1

    frequencies = Counter(value for _, value in present)
    top = sorted(frequencies.items(), key=lambda item: (-item[1], item[0]))[:TOP_VALUES]

    lengths = [len(value) for _, value in present]
    edge_whitespace = sum(1 for _, v in present if v != v.strip() and v.strip() != "")
    case_counts = Counter(_case_bucket(v.strip()) for _, v in present if v.strip() != "")

    class_counts: Counter[str] = Counter()
    numeric_values: list[float] = []
    nonfinite = grouped = 0
    date_counts: Counter[str] = Counter()
    date_invalid: Counter[str] = Counter()
    date_checkable: dict[str, bool] = {}
    tokens: dict[str, list[int]] = {}
    non_blank = 0
    for row_id, value in present:
        text = value.strip()
        if text == "":
            continue
        non_blank += 1
        cls = classify(text)
        class_counts[cls] += 1
        if cls in ("integer", "decimal"):
            number = float(text)
            if math.isfinite(number):
                numeric_values.append(number)
            else:
                nonfinite += 1
        elif cls == "grouped_number":
            grouped += 1
        elif cls == "date":
            shape = _date_shape(text)
            if shape is not None:
                shape_name, valid = shape
                date_counts[shape_name] += 1
                date_checkable[shape_name] = valid is not None
                if valid is False:
                    date_invalid[shape_name] += 1
        if text.lower() in NULL_TOKEN_VOCABULARY:
            tokens.setdefault(value, []).append(row_id)

    numeric: NumericStats | None = None
    if numeric_values:
        ordered = sorted(numeric_values)
        count = len(ordered)
        numeric = NumericStats(
            count=count,
            minimum=ordered[0],
            maximum=ordered[-1],
            mean=math.fsum(ordered) / count,
            median=statistics.median(ordered),
            stdev=statistics.stdev(ordered) if count >= 2 else None,
        )

    candidates = tuple(
        NullTokenCandidate(token=token, count=len(rows), example_rows=tuple(rows[:EXAMPLE_ROWS]))
        for token, rows in sorted(tokens.items(), key=lambda item: (-len(item[1]), item[0]))
    )
    date_patterns = tuple(
        DatePatternCount(
            pattern=shape,
            count=date_counts[shape],
            invalid_count=date_invalid[shape] if date_checkable[shape] else None,
        )
        for shape in sorted(date_counts, key=lambda s: (-date_counts[s], s))
    )
    semantic, share = _semantic_type(dict(class_counts), non_blank)

    return ColumnProfile(
        index=index,
        name=name,
        original_header=original_header,
        row_count=len(cells),
        absent_count=absent,
        empty_string_count=empty,
        unresolved_formula_count=unresolved_formula_count,
        whitespace_only_count=whitespace_only,
        filled_count=len(present),
        distinct_count=len(frequencies),
        top_values=tuple(ValueCount(value=v, count=c) for v, c in top),
        min_length=min(lengths) if lengths else None,
        max_length=max(lengths) if lengths else None,
        mean_length=math.fsum(lengths) / len(lengths) if lengths else None,
        leading_trailing_whitespace_count=edge_whitespace,
        all_upper_count=case_counts["all_upper"],
        all_lower_count=case_counts["all_lower"],
        capitalized_count=case_counts["capitalized"],
        mixed_case_count=case_counts["mixed_case"],
        no_letters_count=case_counts["no_letters"],
        class_counts={cls: class_counts[cls] for cls in _CLASS_ORDER if class_counts[cls]},
        thousands_separator_numeric_count=grouped,
        numeric_nonfinite_count=nonfinite,
        numeric=numeric,
        date_patterns=date_patterns,
        null_token_candidates=candidates,
        native_type_counts=native_type_counts,
        candidate_semantic_type=semantic,
        dominant_share=share,
    )
