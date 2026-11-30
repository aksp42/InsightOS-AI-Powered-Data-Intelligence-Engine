"""Row collection shared by the CSV and Excel readers.

Enforces the row limit *while parsing*, normalizes row width to the header width (recording every
deviation) and keeps interior blank rows (position = row id) while trimming *trailing* blank
rows, which are almost always spreadsheet/export artifacts and would otherwise count against the
row limit.
"""

from __future__ import annotations

from collections.abc import Sequence

from insightos.errors import InputLimitError
from insightos.ingestion.limits import IngestionLimits
from insightos.ingestion.models import IngestionWarning
from insightos.ingestion.table import Cell, Row


class RowCollector:
    def __init__(self, width: int, limits: IngestionLimits) -> None:
        self._width = width
        self._limits = limits
        self._rows: list[Row] = []
        self._pending_blank = 0  # blank rows seen since the last non-blank row
        self._short: list[int] = []
        self._long: list[int] = []
        self._long_empty: list[int] = []
        self._blank_rows: list[int] = []
        self._trailing_blank = 0

    def add(self, cells: Sequence[Cell], *, has_content: bool = False) -> None:
        """Add one parsed record (``cells`` may be empty for a blank line).

        ``has_content`` marks a row whose cells are all absent but which is *not* blank, e.g. an
        Excel row holding only formulas without cached values; it is kept, never trimmed.
        """
        row_id = len(self._rows) + self._pending_blank
        # The limit applies to the width actually parsed for this row, not only to the header,
        # and is checked before any extra cells are discarded.
        if len(cells) > self._limits.max_columns:
            msg = (
                f"data row {row_id} has {len(cells)} cells, over the column limit of "
                f"{self._limits.max_columns} columns"
            )
            raise InputLimitError(msg)

        if len(cells) > self._width:
            extra = cells[self._width :]
            if any(c is not None and c != "" for c in extra):
                self._long.append(row_id)  # non-empty cells beyond the header are not kept
            else:
                self._long_empty.append(row_id)  # only empty strings beyond the header
            cells = cells[: self._width]
        row: tuple[Cell, ...] = tuple(cells)
        if len(row) < self._width:
            if row:  # a blank line is handled below, it is not a short row
                self._short.append(row_id)
            row = (*row, *([None] * (self._width - len(row))))

        if not has_content and all(c is None for c in row):
            self._pending_blank += 1  # a counter only: trailing blanks may be very numerous
            return
        if row_id >= self._limits.max_rows:
            msg = f"input exceeds the row limit of {self._limits.max_rows} data rows"
            raise InputLimitError(msg)
        if (row_id + 1) * self._width > self._limits.max_cells:
            msg = (
                f"input exceeds the cell limit of {self._limits.max_cells} cells "
                f"(data rows x columns; {self._width} columns)"
            )
            raise InputLimitError(msg)
        if self._pending_blank:
            first_blank = len(self._rows)
            self._blank_rows.extend(range(first_blank, first_blank + self._pending_blank))
            self._rows.extend([(None,) * self._width] * self._pending_blank)
            self._pending_blank = 0
        self._rows.append(row)

    def finish(self) -> tuple[list[Row], list[IngestionWarning]]:
        self._trailing_blank = self._pending_blank
        warnings: list[IngestionWarning] = []
        if self._short:
            warnings.append(
                IngestionWarning(
                    code="ROW_TOO_SHORT",
                    message="rows with fewer cells than the header were padded with absent "
                    "(None) cells",
                    count=len(self._short),
                    rows=tuple(self._short),
                )
            )
        if self._long:
            warnings.append(
                IngestionWarning(
                    code="ROW_TOO_LONG",
                    message="rows with non-empty cells beyond the header width; the extra cells "
                    "were not loaded (the original file is preserved unchanged)",
                    count=len(self._long),
                    rows=tuple(self._long),
                )
            )
        if self._long_empty:
            warnings.append(
                IngestionWarning(
                    code="ROW_EXTRA_EMPTY_CELLS",
                    message="rows with only empty cells beyond the header width (e.g. a "
                    "trailing delimiter); the extra empty cells were not loaded",
                    count=len(self._long_empty),
                    rows=tuple(self._long_empty),
                )
            )
        if self._blank_rows:
            warnings.append(
                IngestionWarning(
                    code="BLANK_ROW",
                    message="rows with no cells at all were kept as all-absent rows",
                    count=len(self._blank_rows),
                    rows=tuple(self._blank_rows),
                )
            )
        if self._trailing_blank:
            warnings.append(
                IngestionWarning(
                    code="TRAILING_BLANK_ROWS_TRIMMED",
                    message="blank rows at the end of the input were not loaded",
                    count=self._trailing_blank,
                )
            )
        return self._rows, warnings
