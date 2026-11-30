"""CSV reading: raw preservation, encodings, delimiters, limits, and recorded warnings."""

from __future__ import annotations

from typing import Any

import pytest

from insightos.errors import IngestionParseError, InputLimitError
from insightos.ingestion import IngestionLimits
from insightos.ingestion.csv_reader import CsvReadResult, read_csv_bytes

LIMITS = IngestionLimits()


def read(text: str, **kwargs: Any) -> CsvReadResult:
    return read_csv_bytes(text.encode("utf-8"), LIMITS, **kwargs)


def rows(result: CsvReadResult) -> list[tuple[str | None, ...]]:
    return list(result.table.iter_rows())


def codes(result: CsvReadResult) -> list[str]:
    return [w.code for w in result.warnings]


def test_values_are_preserved_exactly() -> None:
    result = read("id,amount,note\n007,1.50,  padded \n0012,1e3,NULL\n")
    assert rows(result) == [("007", "1.50", "  padded "), ("0012", "1e3", "NULL")]


def test_empty_string_and_absent_are_distinguished() -> None:
    result = read("a,b,c\n1,,3\n4,5\n")
    assert rows(result) == [("1", "", "3"), ("4", "5", None)]
    assert "ROW_TOO_SHORT" in codes(result)


def test_original_headers_and_names_are_both_kept() -> None:
    result = read("id,,id,Name\n1,2,3,4\n")
    assert result.original_headers == ("id", "", "id", "Name")
    assert result.table.column_names == ("id", "unnamed_1", "id__2", "Name")
    assert {"BLANK_HEADER", "DUPLICATE_HEADER"} <= set(codes(result))


def test_bom_is_stripped_and_recorded() -> None:
    result = read_csv_bytes(b"\xef\xbb\xbfa,b\n1,2\n", LIMITS)
    assert result.bom_detected is True
    assert result.table.column_names == ("a", "b")


def test_no_bom_is_recorded_as_false() -> None:
    assert read_csv_bytes(b"a,b\n1,2\n", LIMITS).bom_detected is False


def test_undecodable_bytes_are_an_error_not_a_guess() -> None:
    with pytest.raises(IngestionParseError, match="cannot decode"):
        read_csv_bytes("a\ncafé\n".encode("cp1252"), LIMITS)


def test_explicit_encoding_is_honoured() -> None:
    result = read_csv_bytes("a\ncafé\n".encode("cp1252"), LIMITS, encoding="cp1252")
    assert rows(result) == [("café",)]
    assert result.encoding == "cp1252"


def test_utf16_gets_a_helpful_error() -> None:
    with pytest.raises(IngestionParseError, match="utf-16"):
        read_csv_bytes("a,b\n1,2\n".encode("utf-16"), LIMITS)


def test_unknown_encoding_is_an_error() -> None:
    with pytest.raises(IngestionParseError, match="unknown encoding"):
        read_csv_bytes(b"a\n1\n", LIMITS, encoding="not-a-codec")


@pytest.mark.parametrize(("text", "delimiter"), [("a;b\n1;2\n", ";"), ("a\tb\n1\t2\n", "\t")])
def test_delimiter_is_sniffed_and_recorded(text: str, delimiter: str) -> None:
    result = read(text)
    assert result.delimiter == delimiter
    assert result.delimiter_source == "sniffed"
    assert result.table.column_count == 2


def test_explicit_delimiter_wins() -> None:
    result = read("a|b\n1|2\n", delimiter="|")
    assert result.delimiter_source == "explicit"


def test_undetectable_delimiter_defaults_with_warning() -> None:
    result = read("onlyone\nvalue\n")
    assert result.delimiter == ","
    assert "DELIMITER_DEFAULTED" in codes(result)


def test_multichar_delimiter_is_rejected() -> None:
    with pytest.raises(IngestionParseError):
        read("a,b\n", delimiter=",,")


def test_quoted_fields_with_delimiters_and_newlines() -> None:
    result = read('a,b\n"x,y","line1\nline2"\n')
    assert rows(result) == [("x,y", "line1\nline2")]


def test_crlf_and_lf_give_same_rows() -> None:
    assert rows(read("a,b\r\n1,2\r\n3,4\r\n")) == rows(read("a,b\n1,2\n3,4\n"))


def test_long_rows_are_reported_not_hidden() -> None:
    result = read("a,b\n1,2,3\n4,5,\n6,7\n")
    assert rows(result) == [("1", "2"), ("4", "5"), ("6", "7")]
    by_code = {w.code: w for w in result.warnings}
    assert by_code["ROW_TOO_LONG"].rows == (0,)
    assert by_code["ROW_EXTRA_EMPTY_CELLS"].rows == (1,)


def test_interior_blank_rows_kept_trailing_trimmed() -> None:
    result = read("a,b\n1,2\n\n3,4\n\n\n")
    assert rows(result) == [("1", "2"), (None, None), ("3", "4")]
    by_code = {w.code: w for w in result.warnings}
    assert by_code["BLANK_ROW"].rows == (1,)
    assert by_code["TRAILING_BLANK_ROWS_TRIMMED"].count == 2


def test_empty_file_and_blank_header_line_are_errors() -> None:
    with pytest.raises(IngestionParseError, match="no header"):
        read_csv_bytes(b"", LIMITS)
    with pytest.raises(IngestionParseError, match="no header"):
        read_csv_bytes(b"\n1,2\n", LIMITS)


def test_header_only_file_has_zero_rows() -> None:
    result = read("a,b\n")
    assert result.table.row_count == 0


def test_malformed_quoting_is_an_error_with_a_line() -> None:
    with pytest.raises(IngestionParseError, match="line"):
        read('a,b\n"unterminated,2\n')


def test_row_limit_is_enforced_while_parsing() -> None:
    limits = IngestionLimits(max_rows=3)
    read_csv_bytes(b"a\n1\n2\n3\n", limits)  # exactly at the limit is fine
    with pytest.raises(InputLimitError, match="row limit"):
        read_csv_bytes(b"a\n1\n2\n3\n4\n", limits)


def test_column_limit_is_enforced_on_the_header() -> None:
    with pytest.raises(InputLimitError, match="column limit"):
        read_csv_bytes(b"a,b,c\n1,2,3\n", IngestionLimits(max_columns=2))


def test_trailing_blank_rows_do_not_count_against_row_limit() -> None:
    result = read_csv_bytes(b"a\n1\n2\n\n\n\n", IngestionLimits(max_rows=2))
    assert result.table.row_count == 2


def test_no_value_conversion_happens() -> None:
    result = read('a\nTRUE\n"1,000"\n01/02/2026\n NaN \n')
    assert [r[0] for r in rows(result)] == ["TRUE", "1,000", "01/02/2026", " NaN "]


# --- review finding 1: max_columns applies to every parsed row, not just the header ---
def test_row_wider_than_column_limit_is_rejected_even_if_header_is_narrow() -> None:
    limits = IngestionLimits(max_columns=3)
    with pytest.raises(InputLimitError, match="data row 1 has 5 cells"):
        read_csv_bytes(b"a,b\n1,2\n1,2,3,4,5\n", limits)


def test_wide_row_of_only_empty_cells_is_still_counted_against_the_limit() -> None:
    with pytest.raises(InputLimitError, match="column limit"):
        read_csv_bytes(b"a,b\n1,2,,,,,\n", IngestionLimits(max_columns=3))


def test_overflow_within_the_column_limit_is_reported_not_rejected() -> None:
    result = read_csv_bytes(b"a,b\n1,2,3\n", IngestionLimits(max_columns=3), delimiter=",")
    assert [w.code for w in result.warnings] == ["ROW_TOO_LONG"]


def test_row_exactly_at_the_column_limit_is_accepted() -> None:
    result = read_csv_bytes(b"a,b,c\n1,2,3\n", IngestionLimits(max_columns=3))
    assert result.table.column_count == 3


# --- resource safety: total cell limit (rows x columns) enforced while parsing ---
def test_total_cell_limit_is_enforced_while_parsing() -> None:
    limits = IngestionLimits(max_cells=6)
    ok = read_csv_bytes(b"a,b\n1,2\n3,4\n5,6\n", limits, delimiter=",")  # 3 rows x 2 = 6
    assert ok.table.row_count == 3
    with pytest.raises(InputLimitError, match="cell limit of 6 cells"):
        read_csv_bytes(b"a,b\n1,2\n3,4\n5,6\n7,8\n", limits, delimiter=",")


def test_cell_limit_counts_interior_blank_rows_but_not_trailing_ones() -> None:
    limits = IngestionLimits(max_cells=6)
    ok = read_csv_bytes(b"a,b\n1,2\n3,4\n\n\n\n", limits, delimiter=",")  # trailing blanks trimmed
    assert ok.table.row_count == 2
    with pytest.raises(InputLimitError, match="cell limit"):
        read_csv_bytes(b"a,b\n1,2\n\n\n3,4\n", limits, delimiter=",")  # 4 loaded rows x 2 = 8


def test_header_only_input_loads_no_cells_and_passes_any_cell_limit() -> None:
    assert read_csv_bytes(b"a,b\n", IngestionLimits(max_cells=1)).table.row_count == 0


def test_wide_header_hits_the_cell_limit_on_the_first_data_row() -> None:
    with pytest.raises(InputLimitError, match="cell limit"):
        read_csv_bytes(b"a,b,c,d\n1,2,3,4\n", IngestionLimits(max_cells=3), delimiter=",")
