"""Ingestion into a run: size check before copying, original preservation, artifacts, replay."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from openpyxl import Workbook

from insightos.errors import (
    ArtifactExistsError,
    InputLimitError,
    RunError,
    SheetSelectionError,
    UnsupportedFormatError,
)
from insightos.ingestion import (
    IngestionLimits,
    IngestionResult,
    detect_format,
    ingest_to_run,
    reingest_from_run,
)
from insightos.runs import Run, RunPhase, RunStore

CSV_BYTES = b"id,name,city\n001,Asha ,Delhi\n002,Ravi,\n002,Ravi,\n"


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return RunStore(tmp_path / "runs").create_run()


@pytest.fixture
def csv_path(tmp_path: Path) -> Path:
    path = tmp_path / "data.csv"
    path.write_bytes(CSV_BYTES)
    return path


def test_format_detection() -> None:
    assert detect_format(Path("a.CSV")) == "csv"
    assert detect_format(Path("a.tsv")) == "csv"
    assert detect_format(Path("a.xlsx")) == "xlsx"
    assert detect_format(Path("a.xlsm")) == "xlsx"
    with pytest.raises(UnsupportedFormatError):
        detect_format(Path("a.xls"))


def test_original_is_preserved_byte_for_byte_with_hash(run: Run, csv_path: Path) -> None:
    data = ingest_to_run(run, csv_path, IngestionLimits())
    assert run.input_path().read_bytes() == CSV_BYTES
    assert data.result.sha256 == hashlib.sha256(CSV_BYTES).hexdigest()
    assert data.result.size_bytes == len(CSV_BYTES)
    assert run.verify_input() is True
    assert csv_path.read_bytes() == CSV_BYTES  # the source is untouched


def test_values_survive_ingestion_unchanged(run: Run, csv_path: Path) -> None:
    data = ingest_to_run(run, csv_path, IngestionLimits())
    assert data.table.row(0) == ("001", "Asha ", "Delhi")
    assert data.table.row_count == 3
    assert data.result.original_headers == ("id", "name", "city")


def test_metadata_artifact_is_persisted_in_profile_dir(run: Run, csv_path: Path) -> None:
    ingest_to_run(run, csv_path, IngestionLimits())
    assert (run.root / "profile" / "ingestion.json").is_file()
    assert list((run.root / "input").iterdir()) == [run.input_path()]  # nothing derived in input/
    loaded = run.read_artifact(RunPhase.PROFILE, "ingestion", IngestionResult)
    assert loaded.encoding == "utf-8"
    assert loaded.delimiter == ","
    assert loaded.row_count == 3


def test_oversize_file_is_rejected_before_copying(run: Run, tmp_path: Path) -> None:
    big = tmp_path / "big.csv"
    big.write_bytes(b"a\n" + b"1\n" * 100)
    with pytest.raises(InputLimitError, match="bytes"):
        ingest_to_run(run, big, IngestionLimits(max_file_bytes=50))
    assert list((run.root / "input").iterdir()) == []
    assert run.read_manifest().input_file is None


def test_unsupported_type_is_rejected_before_copying(run: Run, tmp_path: Path) -> None:
    path = tmp_path / "data.json"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(UnsupportedFormatError):
        ingest_to_run(run, path, IngestionLimits())
    assert list((run.root / "input").iterdir()) == []


def test_row_limit_failure_keeps_the_original_but_writes_no_artifact(
    run: Run, csv_path: Path
) -> None:
    with pytest.raises(InputLimitError):
        ingest_to_run(run, csv_path, IngestionLimits(max_rows=1))
    assert run.verify_input() is True
    assert not (run.root / "profile" / "ingestion.json").exists()


def test_ingestion_artifact_is_not_overwritten(run: Run, csv_path: Path) -> None:
    ingest_to_run(run, csv_path, IngestionLimits())
    with pytest.raises(ArtifactExistsError):
        run.write_artifact(
            RunPhase.PROFILE,
            "ingestion",
            run.read_artifact(RunPhase.PROFILE, "ingestion", IngestionResult),
        )


def test_replay_from_stored_original_gives_identical_table(run: Run, tmp_path: Path) -> None:
    path = tmp_path / "semi.csv"
    path.write_bytes(b"\xef\xbb\xbfa;b\n1;x\n2;y\n")
    first = ingest_to_run(run, path, IngestionLimits())
    second = reingest_from_run(run, IngestionLimits())
    assert list(second.table.iter_rows()) == list(first.table.iter_rows())
    assert second.table.column_names == first.table.column_names
    assert second.result.model_dump(exclude={"created_at"}) == first.result.model_dump(
        exclude={"created_at"}
    ) | {"delimiter_source": "explicit"}


def test_excel_requires_explicit_sheet_and_records_it(run: Run, tmp_path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(["a", "b"])
    sheet.append([1, "x"])
    path = tmp_path / "book.xlsx"
    workbook.save(path)

    with pytest.raises(SheetSelectionError):
        ingest_to_run(run, path, IngestionLimits())
    other = RunStore(tmp_path / "runs").create_run()
    data = ingest_to_run(other, path, IngestionLimits(), sheet="Data")
    assert data.result.source_format == "xlsx"
    assert data.result.sheet_name == "Data"
    assert data.result.native_type_counts == {"a": {"int": 1}, "b": {"str": 1}}
    assert reingest_from_run(other, IngestionLimits()).table.row_count == 1


# --- rejected inputs must never leave a misleading partial profile behind ---
def _assert_no_derived_artifacts(run: Run) -> None:
    assert run.verify_input() is True  # the original is kept intact for audit
    assert run.read_manifest().input_file is not None
    profile_dir = run.root / "profile"
    assert list(profile_dir.iterdir()) == []  # no ingestion.json, no profile.json, nothing
    with pytest.raises(RunError, match="no ingestion artifact"):
        reingest_from_run(run, IngestionLimits())


def test_cell_limit_rejection_leaves_no_ingestion_or_profile_artifacts(
    run: Run, csv_path: Path
) -> None:
    with pytest.raises(InputLimitError, match="cell limit"):
        ingest_to_run(run, csv_path, IngestionLimits(max_cells=5))  # data is 3 rows x 3 columns
    _assert_no_derived_artifacts(run)


def test_entry_limit_rejection_leaves_no_ingestion_or_profile_artifacts(
    run: Run, tmp_path: Path
) -> None:
    workbook = Workbook()
    workbook.active.title = "S"
    workbook.active.append(["a"])
    path = tmp_path / "w.xlsx"
    workbook.save(path)
    with pytest.raises(InputLimitError, match="entries"):
        ingest_to_run(run, path, IngestionLimits(max_xlsx_entries=2), sheet="S")
    _assert_no_derived_artifacts(run)
