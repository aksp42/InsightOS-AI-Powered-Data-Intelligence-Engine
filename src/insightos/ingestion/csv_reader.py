"""CSV reading with the standard library only; no type inference, no value conversion.

Policy (implementation baseline for Blueprint V2 section 16, item 9):

* Encoding: strict decoding with an explicit ``encoding`` (default UTF-8). A UTF-8 BOM is
  stripped and recorded. Nothing is guessed; undecodable bytes are an error.
* Delimiter: explicit, else by file extension (``.tsv``), else sniffed from a sample among
  ``, ; TAB |``, else ``,`` with a warning.
* Header: the first record. Quoting is strict; malformed quoting is an error.
"""

from __future__ import annotations

import codecs
import csv
import io
from dataclasses import dataclass
from typing import Literal

from insightos.errors import IngestionParseError, InputLimitError
from insightos.ingestion.collector import RowCollector
from insightos.ingestion.headers import normalize_headers
from insightos.ingestion.limits import IngestionLimits
from insightos.ingestion.models import IngestionWarning
from insightos.ingestion.table import InMemoryTable

DelimiterSource = Literal["explicit", "sniffed", "extension", "default"]
_SNIFF_BYTES = 64 * 1024
_CANDIDATE_DELIMITERS = ",;\t|"
_UTF8_BOM = "﻿"


@dataclass(frozen=True)
class CsvReadResult:
    table: InMemoryTable
    original_headers: tuple[str | None, ...]
    warnings: list[IngestionWarning]
    encoding: str
    bom_detected: bool
    delimiter: str
    delimiter_source: DelimiterSource


def _decode(raw: bytes, encoding: str) -> tuple[str, str, bool]:
    try:
        canonical = codecs.lookup(encoding).name
    except LookupError as exc:
        msg = f"unknown encoding {encoding!r}"
        raise IngestionParseError(msg) from exc
    try:
        text = raw.decode(encoding, errors="strict")
    except UnicodeDecodeError as exc:
        hint = ""
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            hint = " (the file looks like UTF-16; pass encoding='utf-16')"
        msg = (
            f"cannot decode the file as {canonical} at byte {exc.start}{hint}; "
            "specify the correct encoding explicitly"
        )
        raise IngestionParseError(msg) from exc
    bom = text.startswith(_UTF8_BOM)
    if bom:
        text = text[1:]
    return text, canonical, bom


def _choose_delimiter(
    text: str, explicit: str | None, extension_default: str | None
) -> tuple[str, DelimiterSource, list[IngestionWarning]]:
    if explicit is not None:
        if len(explicit) != 1:
            msg = "delimiter must be exactly one character"
            raise IngestionParseError(msg)
        return explicit, "explicit", []
    if extension_default is not None:
        return extension_default, "extension", []
    try:
        dialect = csv.Sniffer().sniff(text[:_SNIFF_BYTES], delimiters=_CANDIDATE_DELIMITERS)
    except csv.Error:
        warning = IngestionWarning(
            code="DELIMITER_DEFAULTED",
            message="the delimiter could not be detected; ',' was assumed",
            count=1,
        )
        return ",", "default", [warning]
    return dialect.delimiter, "sniffed", []


def read_csv_bytes(
    raw: bytes,
    limits: IngestionLimits,
    *,
    encoding: str = "utf-8",
    delimiter: str | None = None,
    extension_default_delimiter: str | None = None,
) -> CsvReadResult:
    text, canonical, bom = _decode(raw, encoding)
    chosen, source, warnings = _choose_delimiter(text, delimiter, extension_default_delimiter)

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=chosen, strict=True)
    try:
        header = next(reader, None)
        if not header:
            msg = "the file has no header row"
            raise IngestionParseError(msg)
        if len(header) > limits.max_columns:
            msg = f"input exceeds the column limit of {limits.max_columns} columns"
            raise InputLimitError(msg)
        collector = RowCollector(len(header), limits)
        for record in reader:
            collector.add(record)
    except csv.Error as exc:
        msg = f"malformed CSV near line {reader.line_num}: {exc}"
        raise IngestionParseError(msg) from exc

    rows, row_warnings = collector.finish()
    originals: tuple[str | None, ...] = tuple(header)
    names, header_warnings = normalize_headers(originals)
    return CsvReadResult(
        table=InMemoryTable(names, rows),
        original_headers=originals,
        warnings=[*warnings, *header_warnings, *row_warnings],
        encoding=canonical,
        bom_detected=bom,
        delimiter=chosen,
        delimiter_source=source,
    )
