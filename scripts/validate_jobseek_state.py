#!/usr/bin/env python3
"""Validate or prepare the Actions-persisted jobseek SQLite state.

Usage:
  python scripts/validate_jobseek_state.py validate [--db data/jobseek.db]
  python scripts/validate_jobseek_state.py prepare  [--db data/jobseek.db]

``validate`` runs after cache restore: corrupt / version-mismatched DBs are
discarded so the run falls back to a fresh database.

``prepare`` runs before cache save: WAL checkpoint + version stamp.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from jobseek.paths import db_path as default_db_path
from jobseek.state_cache import prepare_state_for_cache, validate_restored_state


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "command",
        choices=("validate", "prepare"),
        help="validate after restore, or prepare before save",
    )
    ap.add_argument(
        "--db",
        type=Path,
        default=None,
        help="SQLite path (default: JOBSEEK_DB_PATH / data/jobseek.db)",
    )
    args = ap.parse_args(argv)
    path = Path(args.db) if args.db is not None else default_db_path()

    if args.command == "validate":
        summary = validate_restored_state(path)
    else:
        summary = prepare_state_for_cache(path)

    print(json.dumps(summary, indent=2, sort_keys=True))
    # Always exit 0 for validate — discarding is the recovery path.
    # prepare fails hard if the DB cannot be checkpointed (skip save).
    if args.command == "prepare" and not summary.get("ok"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
