"""Safe, lossless handling of blank and duplicate headers.

The original header cells are always preserved as read. Separately, every column gets a unique,
non-empty *name*:

* a blank header (``None``, ``""`` or whitespace only) becomes ``unnamed_<index>`` (0-based);
* the second and later occurrences of a duplicate become ``<header>__2``, ``__3``, ...;
* generated names never collide with any real header in the file.

Headers are never trimmed or re-cased. Column position is the canonical identity.
"""

from __future__ import annotations

from collections.abc import Sequence

from insightos.ingestion.models import IngestionWarning


def _is_blank(header: str | None) -> bool:
    return header is None or header.strip() == ""


def normalize_headers(
    originals: Sequence[str | None],
) -> tuple[tuple[str, ...], list[IngestionWarning]]:
    reserved = {h for h in originals if h is not None and not _is_blank(h)}
    used: set[str] = set()
    names: list[str] = []
    blank_cols: list[int] = []
    duplicate_cols: list[int] = []

    def fresh(base: str, first_suffix: int) -> str:
        candidate = base if first_suffix == 0 else f"{base}__{first_suffix}"
        suffix = max(first_suffix, 1)
        while candidate in used or candidate in reserved:
            suffix += 1
            candidate = f"{base}__{suffix}"
        return candidate

    for index, header in enumerate(originals):
        if header is None or _is_blank(header):
            name = fresh(f"unnamed_{index}", 0)
            blank_cols.append(index)
        elif header not in used:
            name = header
        else:
            name = fresh(header, 2)
            duplicate_cols.append(index)
        used.add(name)
        names.append(name)

    warnings: list[IngestionWarning] = []
    if blank_cols:
        warnings.append(
            IngestionWarning(
                code="BLANK_HEADER",
                message=f"{len(blank_cols)} blank header(s) were given generated names "
                "(unnamed_<column index>); original headers are preserved",
                count=len(blank_cols),
                columns=tuple(blank_cols),
            )
        )
    if duplicate_cols:
        warnings.append(
            IngestionWarning(
                code="DUPLICATE_HEADER",
                message=f"{len(duplicate_cols)} duplicate header(s) were given unique names "
                "(<header>__2, ...); original headers are preserved",
                count=len(duplicate_cols),
                columns=tuple(duplicate_cols),
            )
        )
    return tuple(names), warnings
