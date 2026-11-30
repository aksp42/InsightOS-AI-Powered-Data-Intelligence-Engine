"""Excel (.xlsx/.xlsm) reading for exactly one explicitly selected sheet.

Policy (implementation baseline):

* ``sheet`` is required; multi-sheet processing is future scope. The error lists the sheets.
* Cached values are read (``data_only``); formulas are never evaluated and formula text is not
  loaded. A formula cell has two very different outcomes, and both are reported explicitly:
  ``FORMULAS_CACHED_VALUES_USED`` (the last calculated value was loaded) and
  ``FORMULA_NO_CACHED_VALUE`` (the file holds no cached value, typically because it was written
  by a library and never opened in a spreadsheet application). In the second case the cell is
  loaded as absent (None) but its value is UNKNOWN, which is not the same as a genuinely empty
  cell; rows holding only such cells are kept, never treated as blank. Detecting this needs a
  second read-only pass over the sheet with formulas visible, so Excel parsing does roughly twice
  the work.
* Values become text without interpretation: strings unchanged, ints via ``str``, floats via
  ``repr`` (shortest round-trip), booleans ``TRUE``/``FALSE``, dates/times in ISO 8601. The
  workbook's native cell type is recorded per column so profiling can compare it with the text.
* Merged cells are reported, not expanded. The header is the first row of the sheet.
"""

from __future__ import annotations

import datetime as dt
import re
import struct
import zipfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from insightos.errors import (
    IngestionParseError,
    InputLimitError,
    SheetSelectionError,
)
from insightos.ingestion.collector import RowCollector
from insightos.ingestion.headers import normalize_headers
from insightos.ingestion.limits import IngestionLimits
from insightos.ingestion.models import IngestionWarning
from insightos.ingestion.table import Cell, InMemoryTable


@dataclass(frozen=True)
class ExcelReadResult:
    table: InMemoryTable
    original_headers: tuple[str | None, ...]
    warnings: list[IngestionWarning]
    sheet_name: str
    available_sheets: tuple[str, ...]
    native_type_counts: dict[str, dict[str, int]]
    formula_cells_without_cached_value: dict[str, int]


def _native_type(value: object, data_type: str) -> str:
    if data_type == "e":
        return "error"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, dt.datetime):
        return "datetime"
    if isinstance(value, dt.date):
        return "date"
    if isinstance(value, dt.time):
        return "time"
    if isinstance(value, dt.timedelta):
        return "timedelta"
    return "other"


def _to_text(value: object) -> Cell:
    if value is None:
        return None
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    return str(value)


_MERGE_TAG = re.compile(rb"<(?:\w+:)?mergeCell\s[^>]*?ref=\"([^\"]+)\"")
_CHUNK = 1024 * 1024


def _merged_ranges(path: Path, part: str) -> tuple[int, str | None] | None:
    """Count merged ranges by scanning the sheet XML (read-only mode does not expose them).

    Returns ``(count, first_range)``, or None when the sheet part cannot be inspected.
    """
    count, first, tail, base, counted_until = 0, None, b"", 0, 0
    try:
        with zipfile.ZipFile(path) as archive, archive.open(part.lstrip("/")) as stream:
            while chunk := stream.read(_CHUNK):
                data = tail + chunk
                for match in _MERGE_TAG.finditer(data):
                    if base + match.start() >= counted_until:  # not seen in an earlier round
                        count += 1
                        counted_until = base + match.end()
                        if first is None:
                            first = match.group(1).decode("ascii", "replace")
                keep = min(len(data), 512)  # a tag split across chunks completes next round
                base += len(data) - keep
                tail = data[len(data) - keep :]
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    return count, first


_EOCD = b"PK\x05\x06"  # end of central directory record
_ZIP64_LOCATOR = b"PK\x06\x07"
_ZIP64_EOCD = b"PK\x06\x06"


def _declared_entry_count(path: Path) -> int | None:
    """Entry count from the zip end-of-central-directory record, without parsing the directory.

    Handles ZIP64. Returns None when the record cannot be read, in which case the exact count
    taken after opening the archive is still enforced.
    """
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            window = min(size, 22 + 65535)  # fixed record + the longest possible comment
            handle.seek(size - window)
            tail = handle.read(window)
            pos = tail.rfind(_EOCD)
            if pos < 0 or len(tail) - pos < 22:
                return None
            total = int(struct.unpack_from("<H", tail, pos + 10)[0])
            if total != 0xFFFF:
                return total
            loc = pos - 20  # the ZIP64 locator sits immediately before the end record
            if loc < 0 or tail[loc : loc + 4] != _ZIP64_LOCATOR:
                return None
            handle.seek(int(struct.unpack_from("<Q", tail, loc + 8)[0]))
            record = handle.read(56)
            if len(record) < 56 or record[:4] != _ZIP64_EOCD:
                return None
            return int(struct.unpack_from("<Q", record, 32)[0])
    except (OSError, struct.error):
        return None


def _check_archive(path: Path, limits: IngestionLimits) -> None:
    """Reject archives with too many entries or too much decompressed data, before any part is
    read.

    The entry count is first read from the end record (cheap, before the central directory is
    parsed), then re-checked exactly after opening. The decompressed total comes from the zip
    directory; ``zipfile`` never returns more bytes than an entry's declared size, so the
    declared total bounds what the parser can decompress.
    """
    declared = _declared_entry_count(path)
    if declared is not None and declared > limits.max_xlsx_entries:
        msg = (
            f"the workbook archive declares {declared} entries, over the limit of "
            f"{limits.max_xlsx_entries} entries"
        )
        raise InputLimitError(msg)
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            entries = len(infos)
            total = sum(info.file_size for info in infos)
    except (zipfile.BadZipFile, OSError) as exc:
        msg = f"cannot open the workbook ({type(exc).__name__}): {exc}"
        raise IngestionParseError(msg) from exc
    if entries > limits.max_xlsx_entries:
        msg = (
            f"the workbook archive has {entries} entries, over the limit of "
            f"{limits.max_xlsx_entries} entries"
        )
        raise InputLimitError(msg)
    if total > limits.max_xlsx_uncompressed_bytes:
        msg = (
            f"the workbook expands to {total} bytes when decompressed, over the limit of "
            f"{limits.max_xlsx_uncompressed_bytes} bytes"
        )
        raise InputLimitError(msg)


def read_excel_file(path: Path, limits: IngestionLimits, *, sheet: str | None) -> ExcelReadResult:
    _check_archive(path, limits)
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:  # BadZipFile, InvalidFileException, openpyxl parse failures
        msg = f"cannot open the workbook ({type(exc).__name__}): {exc}"
        raise IngestionParseError(msg) from exc

    try:
        available = tuple(str(name) for name in workbook.sheetnames)
        if sheet is None:
            msg = "an Excel sheet must be selected explicitly; available sheets: " + ", ".join(
                repr(n) for n in available
            )
            raise SheetSelectionError(msg)
        if sheet not in available:
            msg = f"sheet {sheet!r} not found; available sheets: " + ", ".join(
                repr(n) for n in available
            )
            raise SheetSelectionError(msg)
        worksheet: Any = workbook[sheet]
        if not hasattr(worksheet, "iter_rows"):
            msg = f"sheet {sheet!r} is not a worksheet (for example a chart sheet)"
            raise SheetSelectionError(msg)

        warnings: list[IngestionWarning] = []
        if getattr(worksheet, "sheet_state", "visible") != "visible":
            warnings.append(
                IngestionWarning(
                    code="HIDDEN_SHEET",
                    message=f"the selected sheet {sheet!r} is hidden",
                    count=1,
                )
            )
        part = getattr(worksheet, "_worksheet_path", None)
        merged = _merged_ranges(path, str(part)) if part else None
        if merged is None:
            warnings.append(
                IngestionWarning(
                    code="MERGED_CELLS_NOT_CHECKED",
                    message="merged cells could not be checked for this sheet",
                    count=1,
                )
            )
        elif merged[0]:
            warnings.append(
                IngestionWarning(
                    code="MERGED_CELLS",
                    message=f"{merged[0]} merged range(s) found (first: {merged[1]}); merged "
                    "cells are not expanded, so only the top-left cell of each range has a value",
                    count=merged[0],
                )
            )

        formula_workbook = load_workbook(path, read_only=True, data_only=False)
        try:
            return _read_rows(
                worksheet, formula_workbook[sheet], sheet, available, limits, warnings
            )
        finally:
            formula_workbook.close()
    finally:
        workbook.close()


@dataclass
class _FormulaScan:
    """Formula cells seen in lockstep with the cached-value pass."""

    uncached_by_column: Counter[int]  # data cells: formula present, cached value absent
    uncached_rows: set[int]
    header_uncached_columns: list[int]
    cached_count: int = 0


def _scan_formulas(
    value_cells: Sequence[Any],
    formula_cells: Sequence[Any] | None,
    width: int,
    scan: _FormulaScan,
    row_id: int | None,
) -> bool:
    """Record formula cells in one row; True if the row holds a formula without a cached value."""
    if formula_cells is None:
        return False
    found = False
    for col in range(min(width, len(formula_cells), len(value_cells))):
        if getattr(formula_cells[col], "data_type", "n") != "f":
            continue
        if value_cells[col].value is None:
            found = True
            if row_id is None:
                scan.header_uncached_columns.append(col)
            else:
                scan.uncached_by_column[col] += 1
                scan.uncached_rows.add(row_id)
        else:
            scan.cached_count += 1
    return found


def _formula_warnings(scan: _FormulaScan) -> list[IngestionWarning]:
    warnings: list[IngestionWarning] = []
    uncached = sum(scan.uncached_by_column.values())
    if uncached:
        warnings.append(
            IngestionWarning(
                code="FORMULA_NO_CACHED_VALUE",
                message=f"{uncached} formula cell(s) have no cached value (the file was likely "
                "written by a library and never calculated by a spreadsheet application). They "
                "are loaded as ABSENT (None) but their value is UNKNOWN: they are not genuinely "
                "empty. Open and re-save the workbook in a spreadsheet application to calculate "
                "them",
                count=uncached,
                rows=tuple(sorted(scan.uncached_rows)),
                columns=tuple(sorted(scan.uncached_by_column)),
            )
        )
    if scan.header_uncached_columns:
        warnings.append(
            IngestionWarning(
                code="HEADER_FORMULA_NO_CACHED_VALUE",
                message="header cell(s) hold a formula without a cached value; the header is "
                "unknown and was treated as blank",
                count=len(scan.header_uncached_columns),
                columns=tuple(sorted(scan.header_uncached_columns)),
            )
        )
    if scan.cached_count:
        warnings.append(
            IngestionWarning(
                code="FORMULAS_CACHED_VALUES_USED",
                message=f"{scan.cached_count} formula cell(s) were loaded as their cached (last "
                "calculated) values; formula text is not loaded and nothing is recalculated",
                count=scan.cached_count,
            )
        )
    return warnings


def _read_rows(
    worksheet: Any,
    formula_worksheet: Any,
    sheet: str,
    available: tuple[str, ...],
    limits: IngestionLimits,
    warnings: list[IngestionWarning],
) -> ExcelReadResult:
    iterator = worksheet.iter_rows()
    formula_iter = formula_worksheet.iter_rows()
    header_cells = next(iterator, None)
    formula_header = next(formula_iter, None)
    if header_cells is None:
        msg = f"sheet {sheet!r} is empty (no header row)"
        raise IngestionParseError(msg)
    header_values = [_to_text(c.value) for c in header_cells]
    # Unused columns past the header are dropped, but a header cell holding a formula (whose
    # cached value may be missing) is in use: trimming it would turn its column into overflow.
    formula_flags = [getattr(c, "data_type", "n") == "f" for c in formula_header or []]
    formula_flags += [False] * (len(header_values) - len(formula_flags))
    while header_values and header_values[-1] is None and not formula_flags[len(header_values) - 1]:
        header_values.pop()
    if not header_values:
        msg = f"sheet {sheet!r} has an empty header row"
        raise IngestionParseError(msg)
    width = len(header_values)
    if width > limits.max_columns:
        msg = f"input exceeds the column limit of {limits.max_columns} columns"
        raise InputLimitError(msg)
    scan = _FormulaScan(Counter(), set(), [])
    _scan_formulas(header_cells, formula_header, width, scan, None)

    collector = RowCollector(width, limits)
    raw_types: list[list[str | None]] = []
    for row_id, cells in enumerate(iterator):
        values: list[Cell] = []
        types: list[str | None] = []
        for cell in cells:
            value = cell.value
            values.append(_to_text(value))
            types.append(None if value is None else _native_type(value, cell.data_type))
        # Only cells inside the header width are kept; the collector reports the rest.
        while len(values) > width and values[-1] is None:
            values.pop()
            types.pop()
        raw_types.append(types[:width])
        has_formula = _scan_formulas(cells, next(formula_iter, None), width, scan, row_id)
        collector.add(values, has_content=has_formula)

    rows, row_warnings = collector.finish()
    # `raw_types` lines up with *collected* rows only up to the trimmed tail.
    counts: list[Counter[str]] = [Counter() for _ in range(width)]
    for types in raw_types[: len(rows)]:
        for index, native_name in enumerate(types):
            if native_name is not None:
                counts[index][native_name] += 1

    originals: tuple[str | None, ...] = tuple(header_values)
    names, header_warnings = normalize_headers(originals)
    native = {
        name: dict(sorted(counter.items())) for name, counter in zip(names, counts, strict=True)
    }
    return ExcelReadResult(
        table=InMemoryTable(names, rows),
        original_headers=originals,
        warnings=[*warnings, *header_warnings, *row_warnings, *_formula_warnings(scan)],
        sheet_name=sheet,
        available_sheets=available,
        native_type_counts=native,
        formula_cells_without_cached_value={
            names[col]: n for col, n in sorted(scan.uncached_by_column.items())
        },
    )
