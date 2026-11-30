"""Centralized application configuration.

Precedence (highest first):
    init kwargs > environment variables (``INSIGHTOS_*``) > ``.env`` file
    > TOML config file > built-in defaults.

The TOML file is ``$INSIGHTOS_CONFIG_FILE`` when set (it must exist), otherwise the
repository's ``config/default.toml`` if present. Secrets are `SecretStr`, never belong in
TOML, and are masked by `Settings.public_dict`.
"""

from __future__ import annotations

import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import Field, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from insightos.errors import ConfigurationError

ENV_PREFIX = "INSIGHTOS_"
CONFIG_FILE_ENV_VAR = f"{ENV_PREFIX}CONFIG_FILE"
DEFAULT_CONFIG_FILE = Path(__file__).resolve().parents[2] / "config" / "default.toml"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def resolve_config_file() -> Path | None:
    """Return the TOML file to load, or None when there is none."""
    explicit = os.environ.get(CONFIG_FILE_ENV_VAR)
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            msg = f"{CONFIG_FILE_ENV_VAR} points to a missing file: {path}"
            raise ConfigurationError(msg)
        return path
    return DEFAULT_CONFIG_FILE if DEFAULT_CONFIG_FILE.is_file() else None


class Settings(BaseSettings):
    """Application settings. Immutable once constructed."""

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
    )

    SECRET_FIELDS: ClassVar[frozenset[str]] = frozenset({"llm_api_key"})

    # Storage and logging
    runs_dir: Path = Path("runs")
    log_level: LogLevel = "INFO"
    log_to_file: bool = True

    # Ingestion limits. Provisional (Blueprint V2 section 7.1: finalized during implementation
    # and performance testing). The file size is checked before copying; rows and columns are
    # enforced while parsing.
    ingest_max_file_bytes: int = Field(default=52_428_800, gt=0)
    ingest_max_rows: int = Field(default=500_000, gt=0)
    ingest_max_columns: int = Field(default=1000, gt=0)
    # Total loaded cells (data rows x header width), enforced while parsing CSV and Excel.
    # Rows and columns are limited separately, but their product is what is held in memory.
    # Default 5_000_000 = the row limit (500,000) x 10 columns, a typical table width.
    # Benchmark (this project's sandbox: CPython 3.13, Linux, synthetic mixed text/number/date
    # rows, tracemalloc): a loaded cell costs ~61 B once ingested (peak ~103 B during ingestion)
    # and ~150 B at the peak of ingestion plus profiling. At 5,000,000 cells a 42 MB CSV
    # ingested in 1.1 s, profiled in ~23 s, and the whole process peaked at 653 MiB resident.
    # PROVISIONAL: one machine, synthetic data; very long cell values cost more per cell
    # (the file-size limit bounds total text). Blueprint V2 section 7.1 defers final limits to
    # performance testing.
    ingest_max_cells: int = Field(default=5_000_000, gt=0)
    # .xlsx files are zip archives, so a small file can expand enormously (a "zip bomb"), and
    # the parser holds the shared-strings table in memory. This caps the total decompressed
    # size of all archive parts, checked from the zip directory before any part is read.
    # Default 1_048_576_000 = 20 x the default 50 MiB file limit. Rationale: two generated
    # 50,000-row workbooks expanded 5.2x (mixed random data) and 16.6x (fully repetitive data),
    # so 20x clears realistic files with headroom while a bomb (hundreds of x) is rejected.
    # PROVISIONAL: derived from those samples, not from production data or measured peak
    # memory; Blueprint V2 section 7.1 defers final limits to performance testing.
    ingest_max_xlsx_uncompressed_bytes: int = Field(default=1_048_576_000, gt=0)
    # Entries (parts) in the .xlsx zip archive, checked from the zip's end-of-central-directory
    # record before the directory is parsed or any part opened, then exactly after opening.
    # Default 1_000. Measured archive sizes of generated workbooks: 9 entries for one sheet,
    # 18 for 10 sheets, 58 for 50, 208 for 200 (about one extra entry per sheet; images and
    # charts add more). 1,000 leaves ~5x headroom over the 200-sheet case while rejecting
    # archives padded with tens of thousands of tiny entries. PROVISIONAL, derived from
    # generated files only. Residual risk: an archive whose end record understates its entry
    # count can still make the parser read its whole central directory (bounded by the file-size
    # limit) before the exact post-open count rejects it.
    ingest_max_xlsx_entries: int = Field(default=1000, gt=0)

    # LLM provider is pluggable and not finalized (Blueprint V2, section 7.5).
    llm_provider: str | None = None
    llm_model: str | None = None
    llm_api_key: SecretStr | None = None
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)

    # Privacy: minimum evidence only, never the full dataset, mask sensitive values.
    llm_max_samples_per_column: int = Field(default=10, ge=0)
    privacy_mask_sensitive_values: bool = True

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings, dotenv_settings]
        config_file = resolve_config_file()
        if config_file is not None:
            _reject_unknown_keys(config_file)
            sources.append(TomlConfigSettingsSource(settings_cls, toml_file=config_file))
        return tuple(sources)

    def secret_values(self) -> list[str]:
        """Plain-text secret values, for redaction. Never log or persist the result."""
        values: list[str] = []
        for name in self.SECRET_FIELDS:
            secret = getattr(self, name)
            if isinstance(secret, SecretStr) and secret.get_secret_value():
                values.append(secret.get_secret_value())
        return values

    def public_dict(self) -> dict[str, Any]:
        """JSON-safe view of the settings with secrets replaced by ``<set>`` / ``None``."""
        data: dict[str, Any] = {}
        for name in type(self).model_fields:
            value = getattr(self, name)
            if name in self.SECRET_FIELDS:
                data[name] = "<set>" if value is not None else None
            elif isinstance(value, Path):
                data[name] = str(value)
            else:
                data[name] = value
        return data


def _reject_unknown_keys(path: Path) -> None:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        msg = f"cannot read config file {path}: {exc}"
        raise ConfigurationError(msg) from exc
    unknown = sorted(set(data) - set(Settings.model_fields))
    if unknown:
        msg = f"unknown setting(s) in {path}: {', '.join(unknown)}"
        raise ConfigurationError(msg)
    secrets = sorted(set(data) & Settings.SECRET_FIELDS)
    if secrets:
        msg = f"secrets must not be stored in config files ({path}): {', '.join(secrets)}"
        raise ConfigurationError(msg)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide cached settings. Call ``get_settings.cache_clear()`` to reload."""
    return Settings()
