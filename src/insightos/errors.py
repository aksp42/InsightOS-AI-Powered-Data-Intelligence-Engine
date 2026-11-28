"""Exception hierarchy. Every InsightOS-specific failure derives from `InsightOSError`."""

from __future__ import annotations


class InsightOSError(Exception):
    """Base class for all InsightOS errors."""


class ConfigurationError(InsightOSError):
    """Configuration is missing, unreadable, or invalid."""


class RunError(InsightOSError):
    """A run directory could not be created, opened, or used."""


class RunExistsError(RunError):
    """A run with the requested id already exists."""


class ImmutableInputError(RunError):
    """An attempt was made to replace the run's immutable original input."""


class ArtifactError(InsightOSError):
    """A phase artifact could not be written or read."""


class ArtifactExistsError(ArtifactError):
    """The artifact already exists and overwriting was not requested."""


class ArtifactNotFoundError(ArtifactError):
    """The requested artifact does not exist."""


class IngestionError(InsightOSError):
    """The input file could not be ingested."""


class UnsupportedFormatError(IngestionError):
    """The file type is not supported."""


class InputLimitError(IngestionError):
    """The input exceeds a configured file, row, or column limit."""


class IngestionParseError(IngestionError):
    """The file content could not be parsed (encoding, quoting, empty file, ...)."""


class SheetSelectionError(IngestionError):
    """An Excel sheet was not selected, or the selected sheet is unusable."""


class ProfilingError(InsightOSError):
    """The dataset could not be profiled."""
