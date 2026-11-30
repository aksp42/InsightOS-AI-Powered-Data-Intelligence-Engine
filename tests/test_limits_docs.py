"""Every ingestion limit is documented, with the same default, in README and Blueprint V2."""

from __future__ import annotations

from pathlib import Path

import pytest

from insightos.settings import Settings

LIMIT_FIELDS = sorted(name for name in Settings.model_fields if name.startswith("ingest_max_"))


def test_the_expected_limits_exist() -> None:
    assert LIMIT_FIELDS == [
        "ingest_max_cells",
        "ingest_max_columns",
        "ingest_max_file_bytes",
        "ingest_max_rows",
        "ingest_max_xlsx_entries",
        "ingest_max_xlsx_uncompressed_bytes",
    ]


@pytest.mark.parametrize("document", ["README.md", "INSIGHTOS_PROJECT_BLUEPRINT_V2.md"])
@pytest.mark.parametrize("field", LIMIT_FIELDS)
def test_limit_is_documented_with_its_default(repo_root: Path, document: str, field: str) -> None:
    text = (repo_root / document).read_text(encoding="utf-8")
    default = Settings.model_fields[field].default
    assert f"`{field}`" in text, f"{document} does not mention `{field}`"
    assert f"{default:,}" in text, f"{document} does not state the default {default:,} for {field}"


@pytest.mark.parametrize("document", ["README.md", "INSIGHTOS_PROJECT_BLUEPRINT_V2.md"])
def test_limits_are_labelled_provisional(repo_root: Path, document: str) -> None:
    text = (repo_root / document).read_text(encoding="utf-8").lower()
    assert "provisional" in text


def test_default_toml_and_env_example_list_every_limit(repo_root: Path) -> None:
    toml = (repo_root / "config" / "default.toml").read_text(encoding="utf-8")
    env = (repo_root / ".env.example").read_text(encoding="utf-8")
    for field in LIMIT_FIELDS:
        assert f"{field} = " in toml
        assert f"INSIGHTOS_{field.upper()}=" in env
