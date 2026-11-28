"""Dataset-level profiling over a `RawTable`. Read-only and deterministic."""

from __future__ import annotations

from collections import Counter

from insightos.ingestion.models import IngestionResult
from insightos.ingestion.table import RawTable, Row
from insightos.profiling.columns import profile_column
from insightos.profiling.models import ColumnProfile, DatasetProfile, DuplicateGroup

MAX_DUPLICATE_GROUPS = 10
MAX_IDS_PER_GROUP = 20
MAX_EMPTY_ROW_EXAMPLES = 10


def profile_table(table: RawTable, ingestion: IngestionResult | None = None) -> DatasetProfile:
    """Describe ``table``. ``ingestion`` (optional) adds provenance and Excel native types."""
    originals: tuple[str | None, ...] = (
        ingestion.original_headers if ingestion is not None else (None,) * table.column_count
    )
    columns: list[ColumnProfile] = []
    payload = 0
    for index, name in enumerate(table.column_names):
        cells = table.column(index)
        native = (
            ingestion.native_type_counts.get(name)
            if ingestion is not None and ingestion.native_type_counts is not None
            else None
        )
        unresolved = (
            ingestion.formula_cells_without_cached_value.get(name, 0)
            if ingestion is not None and ingestion.formula_cells_without_cached_value is not None
            else 0
        )
        columns.append(profile_column(index, name, originals[index], cells, native, unresolved))
        payload += sum(len(c.encode("utf-8")) for c in cells if c is not None)

    row_count, column_count = table.row_count, table.column_count
    total = row_count * column_count
    absent = sum(c.absent_count for c in columns)
    empty = sum(c.empty_string_count for c in columns)

    # Rows with discarded non-empty cells are never compared (see DatasetProfile).
    excluded: frozenset[int] = frozenset(
        row_id
        for warning in (ingestion.warnings if ingestion is not None else ())
        if warning.code == "ROW_TOO_LONG"
        for row_id in warning.rows
    )
    counts: Counter[Row] = Counter(
        row for row_id, row in enumerate(table.iter_rows()) if row_id not in excluded
    )
    duplicated = [row for row, n in counts.items() if n > 1]  # insertion (first-seen) order
    sample_keys = duplicated[:MAX_DUPLICATE_GROUPS]
    ids: dict[Row, list[int]] = {row: [] for row in sample_keys}
    empty_rows = 0
    empty_examples: list[int] = []
    for row_id, row in enumerate(table.iter_rows()):
        if row_id not in excluded and row in ids and len(ids[row]) < MAX_IDS_PER_GROUP:
            ids[row].append(row_id)
        if all(c is None or c == "" for c in row):
            empty_rows += 1
            if len(empty_examples) < MAX_EMPTY_ROW_EXAMPLES:
                empty_examples.append(row_id)

    return DatasetProfile(
        source_format=ingestion.source_format if ingestion else None,
        original_filename=ingestion.original_filename if ingestion else None,
        input_sha256=ingestion.sha256 if ingestion else None,
        file_size_bytes=ingestion.size_bytes if ingestion else None,
        row_count=row_count,
        column_count=column_count,
        total_cells=total,
        absent_cells=absent,
        empty_string_cells=empty,
        missing_cells=absent + empty,
        unresolved_formula_cells=sum(c.unresolved_formula_count for c in columns),
        missing_ratio=(absent + empty) / total if total else None,
        duplicate_row_count=sum(n - 1 for n in counts.values() if n > 1),
        duplicate_detection_complete=not excluded,
        rows_excluded_from_duplicate_check=len(excluded),
        duplicate_group_count=len(duplicated),
        duplicate_groups_sample=tuple(
            DuplicateGroup(row_ids=tuple(ids[row]), copies=counts[row]) for row in sample_keys
        ),
        empty_row_count=empty_rows,
        empty_row_examples=tuple(empty_examples),
        empty_columns=tuple(
            c.name for c in columns if c.absent_count + c.empty_string_count == c.row_count
        ),
        cell_payload_bytes=payload,
        columns=tuple(columns),
        ingestion_warning_codes=(
            tuple(sorted({w.code for w in ingestion.warnings})) if ingestion else ()
        ),
    )
