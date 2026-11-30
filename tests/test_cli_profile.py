"""`insightos profile`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from insightos.cli import main


def write_csv(tmp_path: Path) -> Path:
    path = tmp_path / "d.csv"
    path.write_bytes(b"a,b\n1,x\n1,x\nNA,\n")
    return path


def test_profile_creates_a_run_with_artifacts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    assert (
        main(["profile", str(write_csv(tmp_path)), "--runs-dir", str(runs), "--run-id", "r1"]) == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["run_id"] == "r1"
    assert summary["rows"] == 3
    assert summary["duplicate_rows"] == 1
    assert summary["missing_cells"] == 1
    assert (runs / "r1" / "profile" / "profile.json").is_file()
    assert (runs / "r1" / "profile" / "ingestion.json").is_file()
    assert (runs / "r1" / "input" / "d.csv").is_file()


def test_unsupported_file_returns_error_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "d.json"
    path.write_text("{}", encoding="utf-8")
    assert main(["profile", str(path), "--runs-dir", str(tmp_path / "runs")]) == 1
    assert "error:" in capsys.readouterr().err


def test_excel_without_sheet_is_a_clear_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active.append(["a"])
    path = tmp_path / "b.xlsx"
    workbook.save(path)
    assert main(["profile", str(path), "--runs-dir", str(tmp_path / "runs")]) == 1
    assert "sheet must be selected" in capsys.readouterr().err


def test_profile_does_not_print_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("INSIGHTOS_LLM_API_KEY", "sk-very-secret")
    main(["profile", str(write_csv(tmp_path)), "--runs-dir", str(tmp_path / "runs")])
    captured = capsys.readouterr()
    assert "sk-very-secret" not in captured.out + captured.err


def test_limit_rejection_prints_no_summary_and_writes_no_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INSIGHTOS_INGEST_MAX_CELLS", "4")  # the sample is 3 rows x 2 columns
    runs = tmp_path / "runs"
    code = main(["profile", str(write_csv(tmp_path)), "--runs-dir", str(runs), "--run-id", "r1"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""  # no JSON summary that could be mistaken for a result
    assert "cell limit" in captured.err
    assert list((runs / "r1" / "profile").iterdir()) == []
    assert (runs / "r1" / "input" / "d.csv").is_file()  # the original is still preserved
