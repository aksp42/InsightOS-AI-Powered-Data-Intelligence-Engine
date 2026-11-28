"""`RawTable`: the thin dataset handle shared by ingestion and profiling.

Cells are ``str | None``. ``None`` means *absent* (no cell was present); ``""`` is an empty
string that was actually present. Nothing is converted, trimmed or typed. A row's id is its
0-based position among the data rows (the header is not a row). Columns are identified by
position; names are derived, unique labels (see `headers.py`).

The protocol keeps the Pandas-vs-Polars decision reversible (Blueprint V2 section 16, item 10).
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Protocol, runtime_checkable

Cell = str | None
Row = tuple[Cell, ...]


@runtime_checkable
class RawTable(Protocol):
    @property
    def column_names(self) -> tuple[str, ...]: ...

    @property
    def row_count(self) -> int: ...

    @property
    def column_count(self) -> int: ...

    def column(self, index: int) -> list[Cell]:
        """All cells of one column, in row order."""
        ...

    def row(self, row_id: int) -> Row: ...

    def iter_rows(self) -> Iterator[Row]: ...


class InMemoryTable:
    """Row-major in-memory `RawTable`. Immutable by convention (tuples of strings)."""

    def __init__(self, column_names: Sequence[str], rows: Sequence[Row]) -> None:
        self._names = tuple(column_names)
        self._rows = tuple(rows)
        width = len(self._names)
        for row_id, row in enumerate(self._rows):
            if len(row) != width:
                msg = f"row {row_id} has {len(row)} cells, expected {width}"
                raise ValueError(msg)

    @property
    def column_names(self) -> tuple[str, ...]:
        return self._names

    @property
    def row_count(self) -> int:
        return len(self._rows)

    @property
    def column_count(self) -> int:
        return len(self._names)

    def column(self, index: int) -> list[Cell]:
        if not 0 <= index < len(self._names):
            msg = f"column index out of range: {index}"
            raise IndexError(msg)
        return [row[index] for row in self._rows]

    def row(self, row_id: int) -> Row:
        return self._rows[row_id]

    def iter_rows(self) -> Iterator[Row]:
        return iter(self._rows)
