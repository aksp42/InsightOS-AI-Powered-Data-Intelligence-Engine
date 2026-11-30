"""Ingestion limits (provisional; Blueprint V2 section 7.1 defers final values)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from insightos.schemas import InsightOSModel

if TYPE_CHECKING:
    from insightos.settings import Settings


class IngestionLimits(InsightOSModel):
    """Hard limits. File size is checked before copying; rows/columns while parsing."""

    max_file_bytes: int = Field(default=52_428_800, gt=0)
    max_rows: int = Field(default=500_000, gt=0)  # data rows, excluding the header
    max_columns: int = Field(default=1000, gt=0)
    # Total loaded cells (data rows x header width), enforced while parsing. See
    # `Settings.ingest_max_cells` for the rationale.
    max_cells: int = Field(default=5_000_000, gt=0)
    # Total declared decompressed size of every part of an .xlsx (a zip archive). See
    # `Settings.ingest_max_xlsx_uncompressed_bytes` for the rationale.
    max_xlsx_uncompressed_bytes: int = Field(default=1_048_576_000, gt=0)
    # Number of entries (parts) in the .xlsx zip archive. See `Settings.ingest_max_xlsx_entries`.
    max_xlsx_entries: int = Field(default=1000, gt=0)

    @classmethod
    def from_settings(cls, settings: Settings) -> IngestionLimits:
        return cls(
            max_file_bytes=settings.ingest_max_file_bytes,
            max_rows=settings.ingest_max_rows,
            max_columns=settings.ingest_max_columns,
            max_cells=settings.ingest_max_cells,
            max_xlsx_uncompressed_bytes=settings.ingest_max_xlsx_uncompressed_bytes,
            max_xlsx_entries=settings.ingest_max_xlsx_entries,
        )
