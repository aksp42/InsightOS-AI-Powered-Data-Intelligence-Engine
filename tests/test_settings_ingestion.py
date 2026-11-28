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
