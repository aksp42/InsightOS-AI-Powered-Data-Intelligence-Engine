"""Ingestion limits as configuration (provisional defaults, overridable)."""

from __future__ import annotations

import pytest

from insightos.ingestion import IngestionLimits
from insightos.settings import Settings


def test_default_limits_match_provisional_baseline() -> None:
    settings = Settings()
    assert settings.ingest_max_file_bytes == 50 * 1024 * 1024
    assert settings.ingest_max_rows == 500_000
    assert settings.ingest_max_columns == 1000


def test_limits_come_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INSIGHTOS_INGEST_MAX_ROWS", "10")
    limits = IngestionLimits.from_settings(Settings())
    assert limits.max_rows == 10
    assert limits.max_file_bytes == 52_428_800


def test_non_positive_limits_are_rejected() -> None:
    with pytest.raises(ValueError, match="greater than 0"):
        Settings(ingest_max_rows=0)


def test_xlsx_uncompressed_limit_default_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings()
    assert settings.ingest_max_xlsx_uncompressed_bytes == 20 * settings.ingest_max_file_bytes
    monkeypatch.setenv("INSIGHTOS_INGEST_MAX_XLSX_UNCOMPRESSED_BYTES", "12345")
    assert IngestionLimits.from_settings(Settings()).max_xlsx_uncompressed_bytes == 12345


def test_cell_and_entry_limit_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings()
    assert settings.ingest_max_cells == 5_000_000
    assert settings.ingest_max_xlsx_entries == 1000
    monkeypatch.setenv("INSIGHTOS_INGEST_MAX_CELLS", "42")
    monkeypatch.setenv("INSIGHTOS_INGEST_MAX_XLSX_ENTRIES", "7")
    limits = IngestionLimits.from_settings(Settings())
    assert (limits.max_cells, limits.max_xlsx_entries) == (42, 7)


def test_ingestion_limits_defaults_match_settings_defaults() -> None:
    settings = Settings()
    limits = IngestionLimits()
    assert limits == IngestionLimits.from_settings(settings)
