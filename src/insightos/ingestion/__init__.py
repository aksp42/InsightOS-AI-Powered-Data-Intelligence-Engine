"""Data ingestion: load CSV / one Excel sheet losslessly, with every finding recorded."""

from insightos.ingestion.limits import IngestionLimits
from insightos.ingestion.models import IngestionResult, IngestionWarning
from insightos.ingestion.service import (
    IngestedData,
    detect_format,
    ingest_to_run,
    read_file,
    reingest_from_run,
)
from insightos.ingestion.table import InMemoryTable, RawTable

__all__ = [
    "InMemoryTable",
    "IngestedData",
    "IngestionLimits",
    "IngestionResult",
    "IngestionWarning",
    "RawTable",
    "detect_format",
    "ingest_to_run",
    "read_file",
    "reingest_from_run",
]
