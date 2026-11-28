"""Ingestion entry points: read a file, or ingest into a run (store the original, then read it).

The run flow is: check extension and file size *before copying* -> copy the original byte-for-byte
(hashed, read-only) -> parse the stored copy under the row/column limits -> persist
``profile/ingestion.json``. Parsing always reads the stored original, so a run can be reproduced
from its artifacts (`reingest_from_run`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from insightos.errors import (
    ArtifactNotFoundError,
    IngestionError,
    InputLimitError,
    RunError,
    UnsupportedFormatError,
)
from insightos.ingestion.csv_reader import read_csv_bytes
from insightos.ingestion.excel_reader import read_excel_file
from insightos.ingestion.limits import IngestionLimits
from insightos.ingestion.models import IngestionResult, SourceFormat
from insightos.ingestion.table import RawTable
from insightos.logging_setup import get_logger
from insightos.runs import InputFileRef, Run, RunPhase

INGESTION_ARTIFACT = "ingestion"
_LOG = get_logger("ingestion")

_CSV_EXTENSIONS = {".csv": None, ".tsv": "\t"}
_EXCEL_EXTENSIONS = {".xlsx", ".xlsm"}


@dataclass(frozen=True)
class IngestedData:
    """The parsed table together with its persisted-able metadata."""

    result: IngestionResult
    table: RawTable


def detect_format(path: Path) -> SourceFormat:
    suffix = path.suffix.lower()
    if suffix in _CSV_EXTENSIONS:
        return "csv"
    if suffix in _EXCEL_EXTENSIONS:
        return "xlsx"
    msg = f"unsupported file type {path.suffix!r}; supported: .csv, .tsv, .xlsx, .xlsm"
    raise UnsupportedFormatError(msg)


def check_file_size(path: Path, limits: IngestionLimits) -> int:
    """Return the file size, raising before anything is copied or parsed if it is too big."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        msg = f"cannot read input file {path}: {exc}"
        raise IngestionError(msg) from exc
    if size > limits.max_file_bytes:
        msg = f"input file is {size} bytes, over the limit of {limits.max_file_bytes} bytes"
        raise InputLimitError(msg)
    return size


def read_file(
    path: Path,
    ref: InputFileRef,
    limits: IngestionLimits,
    *,
    sheet: str | None = None,
    encoding: str = "utf-8",
    delimiter: str | None = None,
) -> IngestedData:
    """Parse ``path`` (the stored original); ``ref`` supplies filename, hash and size."""
    fmt = detect_format(Path(ref.original_filename))
    check_file_size(path, limits)
    if fmt == "csv":
        extension_default = _CSV_EXTENSIONS[Path(ref.original_filename).suffix.lower()]
        csv_read = read_csv_bytes(
            path.read_bytes(),
            limits,
            encoding=encoding,
            delimiter=delimiter,
            extension_default_delimiter=extension_default,
        )
        result = IngestionResult(
            source_format=fmt,
            original_filename=ref.original_filename,
            sha256=ref.sha256,
            size_bytes=ref.size_bytes,
            encoding=csv_read.encoding,
            bom_detected=csv_read.bom_detected,
            delimiter=csv_read.delimiter,
            delimiter_source=csv_read.delimiter_source,
            row_count=csv_read.table.row_count,
            column_count=csv_read.table.column_count,
            original_headers=csv_read.original_headers,
            column_names=csv_read.table.column_names,
            warnings=tuple(csv_read.warnings),
        )
        return IngestedData(result=result, table=csv_read.table)

    excel_read = read_excel_file(path, limits, sheet=sheet)
    result = IngestionResult(
        source_format=fmt,
        original_filename=ref.original_filename,
        sha256=ref.sha256,
        size_bytes=ref.size_bytes,
        sheet_name=excel_read.sheet_name,
        available_sheets=excel_read.available_sheets,
        native_type_counts=excel_read.native_type_counts,
        formula_cells_without_cached_value=excel_read.formula_cells_without_cached_value,
        row_count=excel_read.table.row_count,
        column_count=excel_read.table.column_count,
        original_headers=excel_read.original_headers,
        column_names=excel_read.table.column_names,
        warnings=tuple(excel_read.warnings),
    )
    return IngestedData(result=result, table=excel_read.table)


def ingest_to_run(
    run: Run,
    source: Path,
    limits: IngestionLimits,
    *,
    sheet: str | None = None,
    encoding: str = "utf-8",
    delimiter: str | None = None,
) -> IngestedData:
    """Store the original in the run, parse it, and persist ``profile/ingestion.json``."""
    source = Path(source)
    detect_format(source)  # reject unsupported types before copying anything
    check_file_size(source, limits)  # reject oversize files before copying
    ref = run.store_input_file(source)
    if not run.verify_input():  # pragma: no cover - would indicate a copy fault
        msg = "stored input does not match its recorded SHA-256"
        raise RunError(msg)
    data = read_file(
        run.input_path(), ref, limits, sheet=sheet, encoding=encoding, delimiter=delimiter
    )
    run.write_artifact(RunPhase.PROFILE, INGESTION_ARTIFACT, data.result)
    _LOG.info(
        "ingested %s: %d rows x %d columns, %d warning kind(s)",
        ref.original_filename,
        data.result.row_count,
        data.result.column_count,
        len(data.result.warnings),
    )
    return data


def reingest_from_run(run: Run, limits: IngestionLimits) -> IngestedData:
    """Re-parse a run's stored original with the options recorded in its ingestion artifact."""
    ref = run.read_manifest().input_file
    if ref is None:
        msg = f"run {run.run_id} has no stored input"
        raise RunError(msg)
    if not run.verify_input():
        msg = f"stored input of run {run.run_id} no longer matches its SHA-256"
        raise RunError(msg)
    try:
        recorded = run.read_artifact(RunPhase.PROFILE, INGESTION_ARTIFACT, IngestionResult)
    except ArtifactNotFoundError:
        msg = f"run {run.run_id} has no ingestion artifact"
        raise RunError(msg) from None
    return read_file(
        run.input_path(),
        ref,
        limits,
        sheet=recorded.sheet_name,
        encoding=recorded.encoding or "utf-8",
        delimiter=recorded.delimiter,
    )
