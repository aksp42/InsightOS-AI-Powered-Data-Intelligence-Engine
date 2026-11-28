"""Profiling entry points. Profiling never modifies data or the stored original."""

from __future__ import annotations

from insightos.ingestion import IngestedData
from insightos.logging_setup import get_logger
from insightos.profiling.dataset import profile_table
from insightos.profiling.models import DatasetProfile
from insightos.runs import Run, RunPhase

PROFILE_ARTIFACT = "profile"
_LOG = get_logger("profiling")


def profile_ingested(data: IngestedData) -> DatasetProfile:
    return profile_table(data.table, data.result)


def profile_to_run(run: Run, data: IngestedData) -> DatasetProfile:
    """Profile ``data`` and persist ``profile/profile.json`` (never overwrites)."""
    profile = profile_ingested(data)
    run.write_artifact(RunPhase.PROFILE, PROFILE_ARTIFACT, profile)
    _LOG.info(
        "profiled %d rows x %d columns: %d missing cells, %d duplicate rows",
        profile.row_count,
        profile.column_count,
        profile.missing_cells,
        profile.duplicate_row_count,
    )
    return profile
