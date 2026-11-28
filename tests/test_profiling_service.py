"""Profiling end to end: ingestion -> profile -> run artifacts; read-only guarantees."""

from __future__ import annotations

from pathlib import Path

import pytest

from insightos.errors import ArtifactExistsError
from insightos.ingestion import IngestionLimits, ingest_to_run
from insightos.profiling import DatasetProfile, profile_to_run
from insightos.runs import Run, RunPhase, RunStore

CSV = b"id,name,,name,age\n001,Asha,x,A,25\n002,Ravi,y,B,N/A\n002,Ravi,y,B,N/A\n003,,z,C,31\n"


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return RunStore(tmp_path / "runs").create_run()


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "people.csv"
    path.write_bytes(CSV)
    return path


def test_profile_artifact_roundtrip_and_provenance(run: Run, source: Path) -> None:
    data = ingest_to_run(run, source, IngestionLimits())
    profile = profile_to_run(run, data)
    loaded = run.read_artifact(RunPhase.PROFILE, "profile", DatasetProfile)
    assert loaded == profile
    assert loaded.input_sha256 == data.result.sha256
    assert loaded.original_filename == "people.csv"
    assert loaded.ingestion_warning_codes == ("BLANK_HEADER", "DUPLICATE_HEADER")


def test_original_headers_survive_into_the_profile(run: Run, source: Path) -> None:
    profile = profile_to_run(run, ingest_to_run(run, source, IngestionLimits()))
    assert [(c.name, c.original_header) for c in profile.columns] == [
        ("id", "id"),
        ("name", "name"),
        ("unnamed_2", ""),
        ("name__2", "name"),
        ("age", "age"),
    ]


def test_profile_findings_for_messy_data(run: Run, source: Path) -> None:
    profile = profile_to_run(run, ingest_to_run(run, source, IngestionLimits()))
    assert profile.duplicate_row_count == 1
    by_name = {c.name: c for c in profile.columns}
    assert by_name["id"].candidate_semantic_type == "identifier_like"  # leading zeros kept
    assert by_name["age"].null_token_candidates[0].token == "N/A"
    assert by_name["name"].empty_string_count == 1
    assert profile.missing_cells == 1  # only the genuinely empty name; "N/A" is not counted


def test_profiling_leaves_the_original_untouched(run: Run, source: Path) -> None:
    data = ingest_to_run(run, source, IngestionLimits())
    before = run.input_path().read_bytes()
    profile_to_run(run, data)
    assert run.input_path().read_bytes() == before == CSV
    assert run.verify_input() is True


def test_profile_is_never_overwritten(run: Run, source: Path) -> None:
    data = ingest_to_run(run, source, IngestionLimits())
    profile_to_run(run, data)
    with pytest.raises(ArtifactExistsError):
        profile_to_run(run, data)


def test_excel_native_types_reach_the_profile(run: Run, tmp_path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "S"
    sheet.append(["n"])
    for value in (1, 2, "x"):
        sheet.append([value])
    path = tmp_path / "b.xlsx"
    workbook.save(path)
    data = ingest_to_run(run, path, IngestionLimits(), sheet="S")
    profile = profile_to_run(run, data)
    assert profile.columns[0].native_type_counts == {"int": 2, "str": 1}
    assert profile.source_format == "xlsx"


# --- review finding 2: overflow cells must not create false exact duplicates ---
def _profile(run: Run, tmp_path: Path, body: bytes) -> DatasetProfile:
    path = tmp_path / "o.csv"
    path.write_bytes(body)
    data = ingest_to_run(run, path, IngestionLimits(), delimiter=",")
    return profile_to_run(run, data)


def test_rows_differing_only_in_discarded_cells_are_not_duplicates(
    run: Run, tmp_path: Path
) -> None:
    profile = _profile(run, tmp_path, b"a,b\n1,2,OVERFLOW-X\n1,2,OVERFLOW-Y\n")
    assert profile.duplicate_row_count == 0
    assert profile.duplicate_group_count == 0
    assert profile.duplicate_detection_complete is False
    assert profile.rows_excluded_from_duplicate_check == 2


def test_identical_overflow_rows_are_also_not_compared(run: Run, tmp_path: Path) -> None:
    # They may well be true duplicates, but equality cannot be proven from loaded cells alone.
    profile = _profile(run, tmp_path, b"a,b\n1,2,Z\n1,2,Z\n")
    assert profile.duplicate_row_count == 0
    assert profile.duplicate_detection_complete is False


def test_unaffected_rows_are_still_counted_exactly(run: Run, tmp_path: Path) -> None:
    profile = _profile(run, tmp_path, b"a,b\n1,2\n1,2,EXTRA\n1,2\n3,4\n")
    assert profile.duplicate_row_count == 1  # rows 0 and 2 only
    assert [g.row_ids for g in profile.duplicate_groups_sample] == [(0, 2)]
    assert profile.rows_excluded_from_duplicate_check == 1
    assert profile.duplicate_detection_complete is False


def test_empty_overflow_cells_do_not_make_detection_incomplete(run: Run, tmp_path: Path) -> None:
    # A trailing delimiter adds only empty strings beyond the header: nothing is lost.
    profile = _profile(run, tmp_path, b"a,b\n1,2,\n1,2,\n")
    assert profile.duplicate_row_count == 1
    assert profile.duplicate_detection_complete is True
    assert profile.rows_excluded_from_duplicate_check == 0


def test_clean_input_reports_complete_duplicate_detection(run: Run, tmp_path: Path) -> None:
    profile = _profile(run, tmp_path, b"a,b\n1,2\n1,2\n")
    assert profile.duplicate_detection_complete is True
    assert profile.duplicate_row_count == 1


def test_unresolved_formulas_are_distinguished_in_the_profile(run: Run, tmp_path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "S"
    sheet.append(["a", "b"])
    sheet.append([1, "=1+1"])  # uncached formula: unknown
    sheet.append([2, None])  # genuinely absent
    path = tmp_path / "f.xlsx"
    workbook.save(path)
    profile = profile_to_run(run, ingest_to_run(run, path, IngestionLimits(), sheet="S"))
    column = {c.name: c for c in profile.columns}["b"]
    assert column.absent_count == 2
    assert column.unresolved_formula_count == 1  # one of the two absent cells is unknown
    assert profile.unresolved_formula_cells == 1
    assert profile.missing_cells == 2
    assert "FORMULA_NO_CACHED_VALUE" in profile.ingestion_warning_codes


def test_csv_profiles_have_no_unresolved_formulas(run: Run, source: Path) -> None:
    profile = profile_to_run(run, ingest_to_run(run, source, IngestionLimits()))
    assert profile.unresolved_formula_cells == 0
    assert all(c.unresolved_formula_count == 0 for c in profile.columns)
