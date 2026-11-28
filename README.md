# InsightOS

**Future Core AI Analytics Engine** - AI-assisted, evidence-driven, end-to-end data
preprocessing and consistency improvement. Primary language: Python **3.11**.

> **Authoritative architecture document: [`INSIGHTOS_PROJECT_BLUEPRINT_V2.md`](INSIGHTOS_PROJECT_BLUEPRINT_V2.md).**
> If this README and Blueprint V2 disagree, Blueprint V2 wins. Unresolved specifications are
> listed in its section 16 (Open Items).

## Status

**Phase 2 - Data Ingestion and Profiling** on top of the accepted Phase 1 foundation.
Implemented: CSV and single-sheet Excel ingestion with the original preserved byte-for-byte,
lossless raw values, recorded warnings, safe handling of blank/duplicate headers, a read-only
deterministic profiler, and `insightos profile`. **Not implemented:** DCQS, detection, LLM
reasoning, cleaning, validation, reporting.

## Core principle

Python executes and measures; the LLM only reasons and recommends. The LLM must not modify raw
data, calculate the score, invent missing values, or emit code. There is no automatic
missing-value imputation in V1, and review-required actions are never auto-executed.

```
Ingestion -> Profiling -> Detection -> Initial DCQS -> LLM Reasoning -> CleaningPlan
          -> Risk/Review Gate -> Cleaning -> Independent Validation -> Final DCQS -> Reporting
```

## Layout

```
src/insightos/
  settings.py        centralized configuration (pydantic-settings)
  schemas/           InsightOSModel (strict, frozen) and VersionedArtifact (schema_version)
  runs/              run directories, immutable input, atomic artifact persistence
  logging_setup.py   logging with secret redaction
  errors.py          exception hierarchy
  ingestion/         CSV/Excel readers, RawTable, limits, IngestionResult (no type inference)
  profiling/         read-only dataset/column profiling, DatasetProfile
  cli.py             `insightos info` / `profile` / `--version`
evaluation/          evaluation harness scaffold (repo-level, not shipped in the wheel)
config/default.toml  non-secret defaults
tests/               Phase 1 and 2 tests
```

Run artifacts live in `runs/<run_id>/` (git-ignored): `manifest.json` plus `input/` (read-only
original, SHA-256 recorded), `profile/`, `detection/`, `scoring/`, `llm/`, `cleaning/`,
`validation/`, `report/`.

## Profiling a file

```
insightos profile data.csv                      # or data.xlsx --sheet "Sheet1"
insightos profile data.csv --encoding cp1252 --delimiter ";" --runs-dir runs
```

This creates `runs/<run_id>/` with the untouched original in `input/` and, in `profile/`,
`ingestion.json` (encoding, delimiter, headers as read, every warning with affected rows) and
`profile.json`. Cells are text: `None` means absent, `""` an empty string; nothing is converted,
trimmed or imputed. Excel needs an explicit `--sheet`.

Limits are provisional settings (Blueprint V2 section 7.1 defers final values to performance
testing): 50 MB file size (checked before copying), 500,000 rows and 1,000 columns (checked while
parsing; the column limit applies to every row's parsed width, not only the header), and, for
`.xlsx`, a total decompressed size of 1,048,576,000 bytes (`ingest_max_xlsx_uncompressed_bytes`).
That last limit guards against zip bombs and is read from the zip directory before any part is
decompressed. It equals 20 x the file limit: two generated 50,000-row workbooks expanded 5.2x
(mixed random data) and 16.6x (fully repetitive data), so 20x admits realistic files with headroom
while a bomb is rejected. It is derived from those samples, not from production data or measured
peak memory (the parser keeps the shared-strings table in memory), so treat it as an engineering
assumption to calibrate. Not covered: a cap on the number of archive entries.

### What `cell_payload_bytes` is (and is not)

`DatasetProfile.cell_payload_bytes` is the total UTF-8 byte length of every present cell value:
a deterministic estimate of data volume. It is **not** memory usage. Python object overhead,
parser buffers and process memory vary by platform and version, are not measured, and would make
profiles non-reproducible. The Blueprint V2 "memory usage" profiling item (section 7.2) is
satisfied by this payload measure only; process memory is deliberately out of scope.

### Excel formulas: "unknown" is not "empty"

Formulas are never calculated or loaded as text; the cached value stored in the file is used.
Two outcomes are reported explicitly in `profile/ingestion.json` and the profile:

- `FORMULAS_CACHED_VALUES_USED`: the last calculated value was loaded.
- `FORMULA_NO_CACHED_VALUE`: the file holds no cached value (typical for workbooks written by a
  library and never opened in a spreadsheet application). The cell is loaded as *absent*
  (`None`), but its value is **unknown**, not empty. The warning lists the affected rows and
  columns, `ColumnProfile.unresolved_formula_count` and `DatasetProfile.unresolved_formula_cells`
  count them, and they remain included in `missing_cells`. A row holding only such cells is kept,
  not treated as blank. A header formula without a cached value gets
  `HEADER_FORMULA_NO_CACHED_VALUE`. Open and re-save the workbook in a spreadsheet application to
  calculate them. Detecting this needs a second read-only pass, so Excel parsing does about twice
  the work.

## Configuration

Precedence (highest first): init kwargs > environment (`INSIGHTOS_*`) > `.env` > TOML file
(`INSIGHTOS_CONFIG_FILE`, else `config/default.toml`) > built-in defaults. Secrets (the LLM API
key) are `SecretStr`, never go in TOML or the repository, and are masked in `insightos info` and
in logs. Copy `.env.example` to `.env` (git-ignored) to set them.

## Development

```
python3.11 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
mypy
insightos info
```

## Security

Never commit `.env`, API keys, or run artifacts. `.gitignore` excludes them.
