"""Blank and duplicate header handling: unique names, originals preserved."""

from __future__ import annotations

from insightos.ingestion.headers import normalize_headers


def test_unique_headers_pass_through_unchanged() -> None:
    names, warnings = normalize_headers(["id", "Name ", "x"])
    assert names == ("id", "Name ", "x")  # no trimming, no re-casing
    assert warnings == []


def test_blank_headers_get_positional_names() -> None:
    names, warnings = normalize_headers(["a", "", None, "  "])
    assert names == ("a", "unnamed_1", "unnamed_2", "unnamed_3")
    assert [w.code for w in warnings] == ["BLANK_HEADER"]
    assert warnings[0].columns == (1, 2, 3)
    assert warnings[0].count == 3


def test_duplicate_headers_get_suffixes() -> None:
    names, warnings = normalize_headers(["a", "a", "a", "b"])
    assert names == ("a", "a__2", "a__3", "b")
    assert warnings[0].code == "DUPLICATE_HEADER"
    assert warnings[0].columns == (1, 2)


def test_generated_names_never_collide_with_real_headers() -> None:
    names, _ = normalize_headers(["a", "a", "a__2", "", "unnamed_3"])
    assert len(set(names)) == len(names)
    assert names[0] == "a"
    assert names[2] == "a__2"  # the real header keeps its name
    assert names[1] not in {"a", "a__2", "unnamed_3"}
    assert names[4] == "unnamed_3"


def test_case_differences_are_not_duplicates() -> None:
    names, warnings = normalize_headers(["Name", "name"])
    assert names == ("Name", "name")
    assert warnings == []


def test_normalization_is_deterministic() -> None:
    headers = ["a", "", "a", None, "b", "b"]
    assert normalize_headers(headers) == normalize_headers(headers)
