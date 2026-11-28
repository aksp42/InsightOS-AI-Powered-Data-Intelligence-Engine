"""Persisted profiling contract. The profile *describes*; it never judges or modifies data."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field

from insightos.schemas import InsightOSModel, VersionedArtifact

SemanticType = Literal[
    "empty",  # no non-blank values
    "insufficient_data",  # fewer non-blank values than the minimum needed to infer a type
    "integer",
    "decimal",
    "boolean",
    "date",
    "identifier_like",  # digit strings with leading zeros (e.g. 007): never treated as numbers
    "text",
    "mixed",  # no single type reaches the dominance threshold
]


class NullTokenCandidate(InsightOSModel):
    """A literal value that *might* denote a null. Flag only: never counted as missing."""

    token: str
    count: int = Field(ge=1)
    example_rows: tuple[int, ...]


class ValueCount(InsightOSModel):
    value: str
    count: int = Field(ge=1)


class NumericStats(InsightOSModel):
    """Statistics over values that are plain integers/decimals (strict syntax only)."""

    count: int = Field(ge=1)
    minimum: float
    maximum: float
    mean: float
    median: float
    stdev: float | None  # sample standard deviation; None when count < 2


class DatePatternCount(InsightOSModel):
    pattern: str  # a shape such as YYYY-MM-DD; shapes like NN/NN/YYYY are ambiguous by design
    count: int = Field(ge=1)
    invalid_count: int | None  # calendar-invalid values; None when the shape is ambiguous


class ColumnProfile(InsightOSModel):
    index: int = Field(ge=0)
    name: str
    original_header: str | None

    row_count: int = Field(ge=0)
    absent_count: int = Field(ge=0)  # no cell present (None)
    empty_string_count: int = Field(ge=0)  # cell present and ""
    # Excel: of the absent cells, how many are formulas with NO cached value. Those are not
    # genuinely empty: their value is unknown. Always 0 for CSV.
    unresolved_formula_count: int = Field(default=0, ge=0)
    whitespace_only_count: int = Field(ge=0)
    filled_count: int = Field(ge=0)  # present and not empty (whitespace-only counts as filled)

    distinct_count: int = Field(ge=0)  # distinct non-empty present values, exact comparison
    top_values: tuple[ValueCount, ...]  # most frequent first; ties by value; exact strings

    # Text patterns (over present, non-empty values)
    min_length: int | None
    max_length: int | None
    mean_length: float | None
    leading_trailing_whitespace_count: int = Field(ge=0)
    all_upper_count: int = Field(ge=0)
    all_lower_count: int = Field(ge=0)
    capitalized_count: int = Field(ge=0)  # e.g. "Delhi", "New Delhi"
    mixed_case_count: int = Field(ge=0)
    no_letters_count: int = Field(ge=0)

    # Value-shape evidence (non-blank values; each value falls in exactly one class)
    class_counts: dict[str, int]
    thousands_separator_numeric_count: int = Field(ge=0)  # e.g. "1,200": reported, not parsed
    numeric_nonfinite_count: int = Field(ge=0)
    numeric: NumericStats | None
    date_patterns: tuple[DatePatternCount, ...]

    null_token_candidates: tuple[NullTokenCandidate, ...]

    storage_type: Literal["text"] = "text"  # ingestion stores every cell as text
    native_type_counts: dict[str, int] | None = None  # Excel only: types as stored in the file
    candidate_semantic_type: SemanticType
    dominant_share: float | None  # share of the winning class among non-blank values


class DuplicateGroup(InsightOSModel):
    row_ids: tuple[int, ...]  # all copies, in row order (truncated to the first 20)
    copies: int = Field(ge=2)


class DatasetProfile(VersionedArtifact):
    SCHEMA_VERSION: ClassVar[str] = "1.0"

    source_format: Literal["csv", "xlsx"] | None
    original_filename: str | None
    input_sha256: str | None
    file_size_bytes: int | None

    row_count: int = Field(ge=0)
    column_count: int = Field(ge=0)
    total_cells: int = Field(ge=0)
    absent_cells: int = Field(ge=0)
    empty_string_cells: int = Field(ge=0)
    # absent + empty string; null *tokens* are not included. For Excel this includes
    # `unresolved_formula_cells`, whose value is unknown rather than empty.
    missing_cells: int = Field(ge=0)
    unresolved_formula_cells: int = Field(default=0, ge=0)
    missing_ratio: float | None

    duplicate_row_count: int = Field(ge=0)  # extra copies beyond the first occurrence
    # Exact-duplicate detection compares only loaded cells. Rows that had non-empty cells
    # discarded at ingestion (ROW_TOO_LONG) cannot be proven equal to any other row, so they are
    # excluded from comparison rather than risk a false "duplicate". When any row is excluded the
    # duplicate counts are a lower bound and `duplicate_detection_complete` is False.
    duplicate_detection_complete: bool = True
    rows_excluded_from_duplicate_check: int = Field(default=0, ge=0)
    duplicate_group_count: int = Field(ge=0)
    duplicate_groups_sample: tuple[DuplicateGroup, ...]  # at most 10 groups

    empty_row_count: int = Field(ge=0)  # rows whose every cell is absent or ""
    empty_row_examples: tuple[int, ...]  # first 10 row ids
    empty_columns: tuple[str, ...]  # columns whose every cell is absent or ""

    # Deterministic size estimate: total UTF-8 bytes of all present cell values. This is
    # payload size, not Python object overhead (which varies by platform and version).
    cell_payload_bytes: int = Field(ge=0)

    columns: tuple[ColumnProfile, ...]
    ingestion_warning_codes: tuple[str, ...] = ()
