"""Data profiling: describe the dataset as it is, without modifying or judging it."""

from insightos.profiling.dataset import profile_table
from insightos.profiling.models import ColumnProfile, DatasetProfile
from insightos.profiling.service import profile_ingested, profile_to_run

__all__ = [
    "ColumnProfile",
    "DatasetProfile",
    "profile_ingested",
    "profile_table",
    "profile_to_run",
]
