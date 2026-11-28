"""Persisted ingestion contract (`IngestionResult`)."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field

from insightos.schemas import InsightOSModel, VersionedArtifact

SourceFormat = Literal["csv", "xlsx"]


class IngestionWarning(InsightOSModel):
    """One kind of ingestion finding, with every affected row/column recorded.

    ``rows`` are 0-based data-row ids; ``columns`` are 0-based column positions. Findings are
    aggregated per code so a million ragged rows is one warning, not a million objects.
    """

    code: str
    message: str
    count: int = Field(ge=1)
    rows: tuple[int, ...] = ()
    columns: tuple[int, ...] = ()


class IngestionResult(VersionedArtifact):
    """Metadata about how the original file was read. The data itself is not stored here."""

    SCHEMA_VERSION: ClassVar[str] = "1.0"

    source_format: SourceFormat
    original_filename: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=0)

    # CSV facts
    encoding: str | None = None
    bom_detected: bool | None = None
    delimiter: str | None = None
    delimiter_source: Literal["explicit", "sniffed", "extension", "default"] | None = None
    # Excel facts
    sheet_name: str | None = None
    available_sheets: tuple[str, ...] = ()
    # Cell value type as stored in the workbook, per column name (Excel only).
    native_type_counts: dict[str, dict[str, int]] | None = None
    # Excel only: per column name, data cells that hold a formula with NO cached value. They are
    # loaded as absent (None) but are not genuinely empty: their value is unknown.
    formula_cells_without_cached_value: dict[str, int] | None = None

    row_count: int = Field(ge=0)
    column_count: int = Field(ge=1)
    original_headers: tuple[str | None, ...]
    column_names: tuple[str, ...]
    warnings: tuple[IngestionWarning, ...] = ()
