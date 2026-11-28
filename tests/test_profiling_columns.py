"""Column profiling: counts, patterns, null-token candidates, semantic type, determinism."""

from __future__ import annotations

import pytest

from insightos.profiling.columns import classify, profile_column


def prof(cells: list[str | None], native: dict[str, int] | None = None):  # type: ignore[no-untyped-def]
    return profile_column(0, "col", "col", cells, native)


def test_absent_empty_and_whitespace_are_counted_separately() -> None:
    p = prof([None, "", "  ", "x"])
    assert (p.absent_count, p.empty_string_count, p.whitespace_only_count) == (1, 1, 1)
    assert p.filled_count == 2  # whitespace-only is present and non-empty
    assert p.row_count == 4


def test_frequencies_are_deterministic_and_exact() -> None:
    p = prof(["b", "a", "b", "a", "c", "A"])
    assert [(v.value, v.count) for v in p.top_values] == [("a", 2), ("b", 2), ("A", 1), ("c", 1)]
    assert p.distinct_count == 4  # "a" and "A" are different exact values


def test_text_length_and_whitespace_patterns() -> None:
    p = prof(["ab", " abcd ", "x"])
    assert (p.min_length, p.max_length) == (1, 6)
    assert p.mean_length == pytest.approx(3.0)
    assert p.leading_trailing_whitespace_count == 1


def test_case_patterns() -> None:
    p = prof(["DELHI", "delhi", "Delhi", "New Delhi", "dElhI", "123"])
    assert p.all_upper_count == 1
    assert p.all_lower_count == 1
    assert p.capitalized_count == 2
    assert p.mixed_case_count == 1
    assert p.no_letters_count == 1


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("12", "integer"),
        ("-7", "integer"),
        ("007", "leading_zero_digits"),
        ("0", "integer"),
        ("1.5", "decimal"),
        (".5", "decimal"),
        ("1e3", "decimal"),
        ("1,200", "grouped_number"),
        ("1,200.50", "grouped_number"),
        ("TRUE", "boolean"),
        ("no", "boolean"),
        ("2026-01-10", "date"),
        ("10-Jan-2026", "date"),
        ("hello", "text"),
        ("12abc", "text"),
    ],
)
def test_value_classes(value: str, expected: str) -> None:
    assert classify(value) == expected


def test_numeric_statistics() -> None:
    p = prof(["1", "2", "3", "4", "x"])
    assert p.numeric is not None
    assert (p.numeric.count, p.numeric.minimum, p.numeric.maximum) == (4, 1.0, 4.0)
    assert p.numeric.mean == 2.5
    assert p.numeric.median == 2.5
    assert p.numeric.stdev == pytest.approx(1.2909944487)


def test_single_numeric_value_has_no_stdev() -> None:
    p = prof(["5", "a", "b"])
    assert p.numeric is not None
    assert p.numeric.stdev is None


def test_non_finite_numbers_are_excluded_from_statistics() -> None:
    p = prof(["1", "2", "1e999"])
    assert p.numeric_nonfinite_count == 1
    assert p.numeric is not None
    assert p.numeric.count == 2


def test_thousands_separator_values_are_reported_not_parsed() -> None:
    p = prof(["1,200", "3,400", "5"])
    assert p.thousands_separator_numeric_count == 2
    assert p.numeric is not None
    assert p.numeric.count == 1


def test_null_tokens_are_candidates_only_never_missing() -> None:
    p = prof(["N/A", "Unknown", "unknown", "-", "ok", "", None])
    tokens = {c.token: c.count for c in p.null_token_candidates}
    assert tokens == {"unknown": 1, "Unknown": 1, "N/A": 1, "-": 1}
    assert p.absent_count + p.empty_string_count == 2  # tokens are NOT counted as missing
    assert p.filled_count == 5


def test_null_token_examples_are_row_ids() -> None:
    p = prof(["a", "NA", "b", "NA"])
    (candidate,) = p.null_token_candidates
    assert candidate.example_rows == (1, 3)


def test_date_shapes_and_validity() -> None:
    p = prof(["2026-01-10", "2026-02-30", "01/10/2026", "10-Jan-2026", "31-Feb-2026"])
    shapes = {d.pattern: (d.count, d.invalid_count) for d in p.date_patterns}
    assert shapes["YYYY-MM-DD"] == (2, 1)
    assert shapes["DD-Mon-YYYY"] == (2, 1)
    assert shapes["NN/NN/YYYY"] == (1, None)  # ambiguous order: not resolved


@pytest.mark.parametrize(
    ("cells", "expected"),
    [
        ([], "empty"),
        ([None, ""], "empty"),
        (["1", "2"], "insufficient_data"),
        (["1", "2", "3"], "integer"),
        (["1", "2.5", "3"], "decimal"),
        (["true", "no", "yes"], "boolean"),
        (["2026-01-01", "2026-01-02", "2026-01-03"], "date"),
        (["001", "002", "003"], "identifier_like"),
        (["a", "b", "c"], "text"),
        (["1", "2", "a", "b"], "mixed"),
        (["1", "2", "3", "4", "x"], "integer"),  # 0.8 reaches the dominance threshold
    ],
)
def test_candidate_semantic_type(cells: list[str | None], expected: str) -> None:
    assert prof(cells).candidate_semantic_type == expected


def test_native_type_counts_are_passed_through() -> None:
    assert prof(["1"], {"int": 1}).native_type_counts == {"int": 1}
    assert prof(["1"]).native_type_counts is None


def test_profiling_is_deterministic_and_does_not_mutate_input() -> None:
    cells: list[str | None] = ["b", None, "a", "NA", "1,000", "2026-01-01", "a"]
    snapshot = list(cells)
    first, second = prof(cells), prof(cells)
    assert first == second
    assert cells == snapshot
