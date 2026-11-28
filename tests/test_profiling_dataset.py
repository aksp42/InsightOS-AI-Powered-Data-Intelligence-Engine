"""Dataset profiling: counts, duplicates, empties, payload size, determinism."""

from __future__ import annotations

from insightos.ingestion import InMemoryTable
from insightos.profiling import profile_table


def table(names: list[str], rows: list[tuple[str | None, ...]]) -> InMemoryTable:
    return InMemoryTable(names, rows)


def test_basic_counts_and_missing_cells() -> None:
    t = table(["a", "b"], [("1", None), ("2", ""), ("3", "x")])
    p = profile_table(t)
    assert (p.row_count, p.column_count, p.total_cells) == (3, 2, 6)
    assert (p.absent_cells, p.empty_string_cells, p.missing_cells) == (1, 1, 2)
    assert p.missing_ratio == 2 / 6


def test_null_tokens_do_not_increase_missing_cells() -> None:
    p = profile_table(table(["a"], [("NA",), ("null",), ("x",)]))
    assert p.missing_cells == 0
    assert sum(len(c.null_token_candidates) for c in p.columns) == 2


def test_exact_duplicate_rows_count_extra_copies_only() -> None:
    t = table(["a", "b"], [("1", "x"), ("2", "y"), ("1", "x"), ("1", "x"), ("2", "y")])
    p = profile_table(t)
    assert p.duplicate_row_count == 3
    assert p.duplicate_group_count == 2
    assert [(g.row_ids, g.copies) for g in p.duplicate_groups_sample] == [
        ((0, 2, 3), 3),
        ((1, 4), 2),
    ]


def test_none_and_empty_string_are_not_duplicates_of_each_other() -> None:
    p = profile_table(table(["a"], [(None,), ("",)]))
    assert p.duplicate_row_count == 0


def test_empty_rows_and_columns() -> None:
    t = table(["a", "b"], [("1", None), (None, ""), ("", None)])
    p = profile_table(t)
    assert p.empty_row_count == 2
    assert p.empty_row_examples == (1, 2)
    assert p.empty_columns == ("b",)


def test_payload_bytes_are_utf8_lengths_of_present_cells() -> None:
    p = profile_table(table(["a"], [("é",), (None,), ("ab",)]))
    assert p.cell_payload_bytes == 2 + 2


def test_header_only_table_is_safe() -> None:
    p = profile_table(table(["a", "b"], []))
    assert (p.row_count, p.total_cells, p.missing_ratio) == (0, 0, None)
    assert p.empty_columns == ("a", "b")  # vacuously empty
    assert p.columns[0].candidate_semantic_type == "empty"


def test_profile_is_deterministic_apart_from_the_timestamp() -> None:
    t = table(["a", "b"], [("1", "x"), ("1", "x"), ("2", None), ("NA", "y")])
    first = profile_table(t).model_dump(exclude={"created_at"})
    second = profile_table(t).model_dump(exclude={"created_at"})
    assert first == second


def test_profiling_does_not_modify_the_table() -> None:
    rows: list[tuple[str | None, ...]] = [("1", None), (" x ", "")]
    t = table(["a", "b"], rows)
    profile_table(t)
    assert list(t.iter_rows()) == rows


def test_provenance_is_absent_without_ingestion_metadata() -> None:
    p = profile_table(table(["a"], [("1",)]))
    assert p.input_sha256 is None
    assert p.columns[0].original_header is None


# --- review finding 5: cell_payload_bytes is UTF-8 payload, not process memory ---
def test_payload_counts_bytes_not_characters_and_ignores_absent_cells() -> None:
    p = profile_table(table(["a", "b"], [("日本", None), ("", "é")]))
    assert p.cell_payload_bytes == 6 + 0 + 2  # 日本 = 6 bytes; "" = 0; é = 2; None = not present


def test_payload_does_not_depend_on_table_shape_or_python_object_overhead() -> None:
    wide = profile_table(table(["a", "b", "c", "d"], [("ab", "cd", "ef", "gh")]))
    tall = profile_table(table(["a"], [("ab",), ("cd",), ("ef",), ("gh",)]))
    assert wide.cell_payload_bytes == tall.cell_payload_bytes == 8


def test_profile_does_not_expose_anything_named_memory() -> None:
    dumped = profile_table(table(["a"], [("x",)])).model_dump()
    assert "cell_payload_bytes" in dumped
    assert not any("memory" in key for key in dumped)
