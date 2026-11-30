"""Excel reading: one explicit sheet, text conversion without interpretation, native types."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from openpyxl import Workbook

from insightos.errors import IngestionParseError, InputLimitError, SheetSelectionError
from insightos.ingestion import IngestionLimits
from insightos.ingestion.excel_reader import read_excel_file

LIMITS = IngestionLimits()


def make_workbook(
    tmp_path: Path, sheets: dict[str, list[list[object]]], name: str = "w.xlsx"
) -> Path:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, data in sheets.items():
        sheet = workbook.create_sheet(title)
        for row in data:
            sheet.append(row)
    path = tmp_path / name
    workbook.save(path)
    return path


def test_sheet_must_be_selected_explicitly(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"One": [["a"], [1]]})
    with pytest.raises(SheetSelectionError, match="'One'"):
        read_excel_file(path, LIMITS, sheet=None)


def test_unknown_sheet_lists_available_sheets(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"A": [["x"]], "B": [["y"]]})
    with pytest.raises(SheetSelectionError, match="'A', 'B'"):
        read_excel_file(path, LIMITS, sheet="C")


def test_only_the_selected_sheet_is_read(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"A": [["x"], [1]], "B": [["y", "z"], [2, 3]]})
    result = read_excel_file(path, LIMITS, sheet="B")
    assert result.sheet_name == "B"
    assert result.available_sheets == ("A", "B")
    assert result.table.column_names == ("y", "z")


def test_values_become_text_without_interpretation(tmp_path: Path) -> None:
    path = make_workbook(
        tmp_path,
        {
            "S": [
                ["s", "i", "f", "b", "d", "t"],
                ["007", 5, 1.5, True, dt.datetime(2026, 1, 10, 13, 30), dt.time(8, 15)],
                [" x ", 0, 0.1, False, dt.datetime(2026, 1, 11), dt.time(0, 0)],
            ]
        },
    )
    result = read_excel_file(path, LIMITS, sheet="S")
    assert list(result.table.iter_rows()) == [
        ("007", "5", "1.5", "TRUE", "2026-01-10T13:30:00", "08:15:00"),
        (" x ", "0", "0.1", "FALSE", "2026-01-11T00:00:00", "00:00:00"),
    ]


def test_native_types_are_recorded_per_column(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["v"], ["1"], [2], [3.5], ["x"], [None], [True]]})
    result = read_excel_file(path, LIMITS, sheet="S")
    assert result.native_type_counts["v"] == {"bool": 1, "float": 1, "int": 1, "str": 2}


def test_blank_and_duplicate_headers_are_safe(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", None, "a", "b"], [1, 2, 3, 4]]})
    result = read_excel_file(path, LIMITS, sheet="S")
    assert result.original_headers == ("a", None, "a", "b")
    assert result.table.column_names == ("a", "unnamed_1", "a__2", "b")


def test_absent_cells_are_none_and_trailing_blank_rows_trimmed(tmp_path: Path) -> None:
    path = make_workbook(
        tmp_path, {"S": [["a", "b"], [1, None], [None, None], [3, 4], [None, None]]}
    )
    result = read_excel_file(path, LIMITS, sheet="S")
    assert list(result.table.iter_rows()) == [("1", None), (None, None), ("3", "4")]
    codes = {w.code for w in result.warnings}
    assert {"BLANK_ROW", "TRAILING_BLANK_ROWS_TRIMMED"} <= codes


def test_merged_cells_are_reported(tmp_path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["a", "b"])
    sheet.append([1, 2])
    sheet.merge_cells("A2:B2")
    path = tmp_path / "m.xlsx"
    workbook.save(path)
    result = read_excel_file(path, LIMITS, sheet=workbook.active.title)
    assert "MERGED_CELLS" in {w.code for w in result.warnings}


def test_hidden_sheet_is_reported(tmp_path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["a"])
    sheet.sheet_state = "hidden"
    workbook.create_sheet("Other")
    path = tmp_path / "h.xlsx"
    workbook.save(path)
    result = read_excel_file(path, LIMITS, sheet=workbook.worksheets[0].title)
    assert "HIDDEN_SHEET" in {w.code for w in result.warnings}


def test_limits_enforced_while_parsing(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, 2], [3, 4], [5, 6]]})
    with pytest.raises(InputLimitError, match="row limit"):
        read_excel_file(path, IngestionLimits(max_rows=2), sheet="S")
    with pytest.raises(InputLimitError, match="column limit"):
        read_excel_file(path, IngestionLimits(max_columns=1), sheet="S")


def test_empty_sheet_is_an_error(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": []})
    with pytest.raises(IngestionParseError):
        read_excel_file(path, LIMITS, sheet="S")


def test_corrupt_workbook_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.xlsx"
    path.write_bytes(b"this is not a zip file")
    with pytest.raises(IngestionParseError, match="cannot open"):
        read_excel_file(path, LIMITS, sheet="S")


def test_merged_range_scan_handles_tags_split_across_chunks(tmp_path: Path) -> None:
    import zipfile

    from insightos.ingestion.excel_reader import _CHUNK, _merged_ranges

    tag = b'<mergeCell ref="A1:B2"/>'
    for split in (1, 5, len(tag) - 1):  # the tag straddles the 1 MiB read boundary
        filler = b" " * (_CHUNK - split)
        content = filler + tag + b" " * 10 + tag + b"<mergeCells count='2'/>"
        path = tmp_path / f"s{split}.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("xl/worksheets/sheet1.xml", content)
        assert _merged_ranges(path, "/xl/worksheets/sheet1.xml") == (2, "A1:B2")


def test_merged_range_scan_reports_uninspectable_sheet(tmp_path: Path) -> None:
    from insightos.ingestion.excel_reader import _merged_ranges

    path = make_workbook(tmp_path, {"S": [["a"], [1]]})
    assert _merged_ranges(path, "xl/worksheets/missing.xml") is None


# --- review finding 1: max_columns applies to every parsed row, not just the header ---
def test_excel_row_wider_than_column_limit_is_rejected(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, 2], [1, 2, 3, 4, 5]]})
    with pytest.raises(InputLimitError, match="data row 1 has 5 cells"):
        read_excel_file(path, IngestionLimits(max_columns=3), sheet="S")


def test_excel_overflow_within_the_limit_is_reported(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, 2, 3]]})
    result = read_excel_file(path, IngestionLimits(max_columns=3), sheet="S")
    assert [w.code for w in result.warnings] == ["ROW_TOO_LONG"]


def test_excel_padding_beyond_the_used_range_is_not_counted(tmp_path: Path) -> None:
    # One far-right cell widens every row the reader yields; empty padding must not trip the limit.
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, 2], [3, 4]]})
    result = read_excel_file(path, IngestionLimits(max_columns=2), sheet="S")
    assert result.table.row_count == 2


# --- review finding 3: decompressed-size (zip bomb) protection ---
def _declared_total(path: Path) -> int:
    import zipfile

    with zipfile.ZipFile(path) as archive:
        return sum(info.file_size for info in archive.infolist())


def test_workbook_over_the_decompressed_limit_is_rejected(tmp_path: Path) -> None:
    data: list[list[object]] = [["a"]]
    for _ in range(500):
        data.append(["x" * 50])
    path = make_workbook(tmp_path, {"S": data})
    limits = IngestionLimits(max_xlsx_uncompressed_bytes=1000)
    with pytest.raises(InputLimitError, match=r"expands to \d+ bytes when decompressed"):
        read_excel_file(path, limits, sheet="S")


def test_limit_boundary_is_inclusive(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a"], [1]]})
    total = _declared_total(path)
    ok = read_excel_file(path, IngestionLimits(max_xlsx_uncompressed_bytes=total), sheet="S")
    assert ok.table.row_count == 1
    with pytest.raises(InputLimitError):
        read_excel_file(path, IngestionLimits(max_xlsx_uncompressed_bytes=total - 1), sheet="S")


def test_zip_bomb_is_rejected_from_the_directory_without_decompressing(tmp_path: Path) -> None:
    import zipfile

    path = tmp_path / "bomb.xlsx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/sharedStrings.xml", b"\0" * (50 * 1024 * 1024))  # ~50 KB on disk
    assert path.stat().st_size < 200_000
    with pytest.raises(InputLimitError, match="decompressed"):
        read_excel_file(path, IngestionLimits(max_xlsx_uncompressed_bytes=1024 * 1024), sheet="S")


def test_the_default_limit_admits_ordinary_workbooks(tmp_path: Path) -> None:
    data: list[list[object]] = [["a", "b"]]
    for i in range(2000):
        data.append([i, "text"])
    path = make_workbook(tmp_path, {"S": data})
    assert read_excel_file(path, LIMITS, sheet="S").table.row_count == 2000


def test_default_limit_is_twenty_times_the_default_file_limit() -> None:
    limits = IngestionLimits()
    assert limits.max_xlsx_uncompressed_bytes == 20 * limits.max_file_bytes


# --- review finding 4: formulas without cached values are not "genuinely absent" cells ---
def _with_cached_values(path: Path, cached: dict[str, str]) -> Path:
    """Copy a workbook, writing cached values for the given formulas (as Excel does on save).

    ``cached`` maps formula text (without ``=``) to its cached value. The writer serialises the
    empty cached value as ``<v></v>`` or ``<v />`` depending on the platform's XML backend, so
    both forms are matched.
    """
    import re
    import zipfile

    out = path.with_name("cached_" + path.name)
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                text = data.decode("utf-8")
                for formula, value in cached.items():
                    pattern = re.compile(rf"(<f>{re.escape(formula)}</f>)(?:<v></v>|<v\s*/>)")
                    text, replaced = pattern.subn(rf"\g<1><v>{value}</v>", text)
                    assert replaced == 1, f"formula {formula!r} not found exactly once"
                data = text.encode("utf-8")
            zout.writestr(info, data)
    return out


def test_formula_without_cached_value_is_reported_as_unknown_not_empty(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, "=1+1"], ["x", "=A3*2"]]})
    result = read_excel_file(path, LIMITS, sheet="S")
    assert list(result.table.iter_rows()) == [("1", None), ("x", None)]  # loaded as absent...
    warning = next(w for w in result.warnings if w.code == "FORMULA_NO_CACHED_VALUE")
    assert warning.count == 2  # ...but explicitly flagged
    assert warning.rows == (0, 1)
    assert warning.columns == (1,)
    assert "UNKNOWN" in warning.message
    assert result.formula_cells_without_cached_value == {"b": 2}


def test_genuinely_absent_cells_raise_no_formula_warning(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, None], [None, 2]]})
    result = read_excel_file(path, LIMITS, sheet="S")
    assert not any("FORMULA" in w.code for w in result.warnings)
    assert result.formula_cells_without_cached_value == {}


def test_formula_with_cached_value_loads_the_value_and_says_so(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, "=1+1"]]})
    cached = _with_cached_values(path, {"1+1": "2"})
    result = read_excel_file(cached, LIMITS, sheet="S")
    assert list(result.table.iter_rows()) == [("1", "2")]
    codes = {w.code: w for w in result.warnings}
    assert codes["FORMULAS_CACHED_VALUES_USED"].count == 1
    assert "FORMULA_NO_CACHED_VALUE" not in codes
    assert result.formula_cells_without_cached_value == {}


def test_mixed_cached_and_uncached_formulas_are_counted_separately(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, "=1+1"], [2, "=2+2"]]})
    cached = _with_cached_values(path, {"1+1": "2"})
    result = read_excel_file(cached, LIMITS, sheet="S")
    codes = {w.code: w for w in result.warnings}
    assert codes["FORMULAS_CACHED_VALUES_USED"].count == 1
    assert codes["FORMULA_NO_CACHED_VALUE"].count == 1
    assert codes["FORMULA_NO_CACHED_VALUE"].rows == (1,)


def test_row_holding_only_an_uncached_formula_is_not_treated_as_blank(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, 2], [None, "=A2+1"]]})
    result = read_excel_file(path, LIMITS, sheet="S")
    assert result.table.row_count == 2  # the formula-only last row is kept, not trimmed
    codes = {w.code for w in result.warnings}
    assert "TRAILING_BLANK_ROWS_TRIMMED" not in codes
    assert "BLANK_ROW" not in codes
    assert "FORMULA_NO_CACHED_VALUE" in codes


def test_header_formula_without_cached_value_is_reported(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", '="b"'], [1, 2]]})
    result = read_excel_file(path, LIMITS, sheet="S")
    assert "HEADER_FORMULA_NO_CACHED_VALUE" in {w.code for w in result.warnings}
    assert result.table.column_names == ("a", "unnamed_1")


# --- resource safety: total cell limit (rows x columns) enforced while parsing ---
def test_excel_total_cell_limit_is_enforced(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a", "b"], [1, 2], [3, 4], [5, 6]]})
    assert read_excel_file(path, IngestionLimits(max_cells=6), sheet="S").table.row_count == 3
    with pytest.raises(InputLimitError, match="cell limit of 5 cells"):
        read_excel_file(path, IngestionLimits(max_cells=5), sheet="S")


# --- resource safety: archive entry count, from the zip end record before opening parts ---
def _entry_count(path: Path) -> int:
    import zipfile

    with zipfile.ZipFile(path) as archive:
        return len(archive.infolist())


def _zip_with_entries(path: Path, count: int) -> Path:
    import zipfile

    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
        for index in range(count):
            archive.writestr(f"e{index}", b"")
    return path


def test_entry_limit_boundary_is_inclusive(tmp_path: Path) -> None:
    path = make_workbook(tmp_path, {"S": [["a"], [1]]})
    entries = _entry_count(path)
    ok = read_excel_file(path, IngestionLimits(max_xlsx_entries=entries), sheet="S")
    assert ok.table.row_count == 1
    with pytest.raises(InputLimitError, match=r"has \d+ entries|declares \d+ entries"):
        read_excel_file(path, IngestionLimits(max_xlsx_entries=entries - 1), sheet="S")


def test_excess_entries_are_rejected_before_any_part_is_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zipfile

    path = _zip_with_entries(tmp_path / "many.xlsx", 50)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("the archive must not be opened once the end record is over the limit")

    monkeypatch.setattr(zipfile, "ZipFile", forbidden)
    with pytest.raises(InputLimitError, match="declares 50 entries"):
        read_excel_file(path, IngestionLimits(max_xlsx_entries=10), sheet="S")


def test_declared_entry_count_handles_zip64(tmp_path: Path) -> None:
    from insightos.ingestion.excel_reader import _declared_entry_count

    path = _zip_with_entries(tmp_path / "huge.xlsx", 65_540)  # > 65,535 forces a ZIP64 record
    assert _declared_entry_count(path) == 65_540
    with pytest.raises(InputLimitError, match="declares 65540 entries"):
        read_excel_file(path, LIMITS, sheet="S")


def test_understated_end_record_is_still_caught_by_the_exact_count(tmp_path: Path) -> None:
    import struct

    path = _zip_with_entries(tmp_path / "liar.xlsx", 50)
    data = bytearray(path.read_bytes())
    pos = data.rfind(b"PK\x05\x06")
    struct.pack_into("<HH", data, pos + 8, 1, 1)  # claim a single entry
    path.write_bytes(bytes(data))
    from insightos.ingestion.excel_reader import _declared_entry_count

    assert _declared_entry_count(path) == 1  # the cheap pre-check is fooled...
    with pytest.raises(InputLimitError, match="has 50 entries"):  # ...the exact check is not
        read_excel_file(path, IngestionLimits(max_xlsx_entries=10), sheet="S")


def test_non_zip_input_has_no_declared_entry_count(tmp_path: Path) -> None:
    from insightos.ingestion.excel_reader import _declared_entry_count

    path = tmp_path / "plain.xlsx"
    path.write_bytes(b"not a zip at all")
    assert _declared_entry_count(path) is None
    with pytest.raises(IngestionParseError, match="cannot open"):
        read_excel_file(path, LIMITS, sheet="S")


def test_many_sheet_workbook_is_within_the_default_entry_limit(tmp_path: Path) -> None:
    sheets: dict[str, list[list[object]]] = {f"S{i}": [["a"], [i]] for i in range(60)}
    path = make_workbook(tmp_path, sheets)
    assert _entry_count(path) < LIMITS.max_xlsx_entries
    assert read_excel_file(path, LIMITS, sheet="S7").table.row_count == 1
