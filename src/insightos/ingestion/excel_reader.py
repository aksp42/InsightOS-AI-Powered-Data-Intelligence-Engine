"""Excel (.xlsx/.xlsm) reading for exactly one explicitly selected sheet.

Policy (implementation baseline):

* ``sheet`` is required; multi-sheet processing is future scope. The error lists the sheets.
* Cached values are read (``data_only``); formulas are not evaluated or shown. A formula that
  Excel never calculated therefore appears as an absent cell. This is a known limitation.
* Values become text without interpretation: strings unchanged, ints via ``str``, floats via
  ``repr`` (shortest round-trip), booleans ``TRUE``/``FALSE``, dates/times in ISO 8601. The
  workbook's native cell type is recorded per column so profiling can compare it with the text.
* Merged cells are reported, not expanded. The header is the first row of the sheet.
"""

from __future__ import annotations

import datetime as dt
import re
import zipfile
from collections import Counter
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


def _check_decompressed_size(path: Path, limits: IngestionLimits) -> None:
    """Reject archives that would expand beyond the limit, before any part is read.

    The total comes from the zip central directory. ``zipfile`` never returns more bytes than an
    entry's declared size, so the declared total bounds what the parser can decompress.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            total = sum(info.file_size for info in archive.infolist())
    except (zipfile.BadZipFile, OSError) as exc:
        msg = f"cannot open the workbook ({type(exc).__name__}): {exc}"
        raise IngestionParseError(msg) from exc
    if total > limits.max_xlsx_uncompressed_bytes:
        msg = (
            f"the workbook expands to {total} bytes when decompressed, over the limit of "
            f"{limits.max_xlsx_uncompressed_bytes} bytes"
        )
        raise InputLimitError(msg)


def read_excel_file(path: Path, limits: IngestionLimits, *, sheet: str | None) -> ExcelReadResult:
    _check_decompressed_size(path, limits)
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

        iterator = worksheet.iter_rows()
        header_cells = next(iterator, None)
        if header_cells is None:
            msg = f"sheet {sheet!r} is empty (no header row)"
            raise IngestionParseError(msg)
        header_values = [_to_text(c.value) for c in header_cells]
        while header_values and header_values[-1] is None:  # unused columns past the header
            header_values.pop()
        if not header_values:
            msg = f"sheet {sheet!r} has an empty header row"
            raise IngestionParseError(msg)
        width = len(header_values)
        if width > limits.max_columns:
            msg = f"input exceeds the column limit of {limits.max_columns} columns"
            raise InputLimitError(msg)

        collector = RowCollector(width, limits)
        raw_types: list[list[str | None]] = []
        for cells in iterator:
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
            collector.add(values)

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
            warnings=[*warnings, *header_warnings, *row_warnings],
            sheet_name=sheet,
            available_sheets=available,
            native_type_counts=native,
        )
    finally:
        workbook.close()
