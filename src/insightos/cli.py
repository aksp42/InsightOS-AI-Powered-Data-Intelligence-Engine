"""Command-line entry point: ``--version``, ``info`` and ``profile``."""

from __future__ import annotations

import argparse
import json
import platform
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from insightos import __version__
from insightos.errors import ConfigurationError, InsightOSError
from insightos.ingestion import IngestionLimits, ingest_to_run
from insightos.logging_setup import configure_logging
from insightos.profiling import profile_to_run
from insightos.runs import RunPhase, RunStore
from insightos.settings import Settings


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="insightos",
        description="InsightOS - AI-assisted, evidence-driven data preprocessing.",
    )
    parser.add_argument("--version", action="version", version=f"insightos {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("info", help="print the effective configuration (secrets masked) as JSON")
    profile = sub.add_parser(
        "profile",
        help="ingest a CSV/Excel file into a new run and profile it (read-only)",
    )
    profile.add_argument("file", type=Path, help="CSV, TSV or Excel (.xlsx/.xlsm) file")
    profile.add_argument("--sheet", help="Excel sheet name (required for Excel files)")
    profile.add_argument("--encoding", default="utf-8", help="CSV encoding (default: utf-8)")
    profile.add_argument("--delimiter", help="CSV delimiter (default: detected)")
    profile.add_argument("--runs-dir", type=Path, help="override the runs directory")
    profile.add_argument("--run-id", help="use this run id instead of a generated one")
    return parser


def _cmd_info() -> int:
    settings = Settings()
    payload = {
        "insightos_version": __version__,
        "python_version": platform.python_version(),
        "settings": settings.public_dict(),
        "run_phase_dirs": [phase.value for phase in RunPhase],
    }
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_profile(args: argparse.Namespace) -> int:
    settings = Settings()
    store = RunStore(args.runs_dir if args.runs_dir is not None else settings.runs_dir)
    run = store.create_run(args.run_id)
    configure_logging(settings, run_log_path=run.log_path)
    data = ingest_to_run(
        run,
        args.file,
        IngestionLimits.from_settings(settings),
        sheet=args.sheet,
        encoding=args.encoding,
        delimiter=args.delimiter,
    )
    profile = profile_to_run(run, data)
    summary = {
        "run_id": run.run_id,
        "run_dir": str(run.root),
        "artifacts": ["profile/ingestion.json", "profile/profile.json"],
        "source_format": data.result.source_format,
        "rows": profile.row_count,
        "columns": profile.column_count,
        "missing_cells": profile.missing_cells,
        "duplicate_rows": profile.duplicate_row_count,
        "ingestion_warnings": [{"code": w.code, "count": w.count} for w in data.result.warnings],
        "column_summary": [
            {
                "name": c.name,
                "semantic_type": c.candidate_semantic_type,
                "missing": c.absent_count + c.empty_string_count,
                "null_token_candidates": len(c.null_token_candidates),
            }
            for c in profile.columns
        ],
    }
    print(json.dumps(summary, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "info":
            return _cmd_info()
        if args.command == "profile":
            return _cmd_profile(args)
    except (ConfigurationError, ValidationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except InsightOSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    parser.error(f"unknown command: {args.command}")  # pragma: no cover - argparse guards this
    return 2  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
