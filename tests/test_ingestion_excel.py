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
    with pytest.raises(InputLimitError, match="expands to .* bytes when decompressed"):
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
