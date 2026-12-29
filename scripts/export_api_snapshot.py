#!/usr/bin/env python3
"""Export the GitHired API/MCP dataset snapshot.

Usage:
  python3 scripts/export_api_snapshot.py [--db PATH] [--out PATH] [--limit N]

Writes a versioned JSON snapshot used by the Cloudflare Worker (bundled and/or R2).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=None)
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "api" / "data" / "jobs.snapshot.json",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Soft count ceiling (default: publish all eligible within size budget)",
    )
    parser.add_argument("--max-age-days", type=int, default=21)
    parser.add_argument(
        "--jobs-json",
        type=Path,
        default=None,
        help="Optional fixture list of raw job dicts (skips DB)",
    )
    parser.add_argument(
        "--prior-snapshot",
        type=Path,
        default=None,
        help="Prior API snapshot used to preserve first_seen (default: --out if it exists)",
    )
    args = parser.parse_args(argv)

    from jobseek.api_snapshot import build_api_snapshot, write_api_snapshot
    from jobseek.fx_usd_cad import resolve_export_usd_to_cad
    from jobseek.public_shortlist.export import DEFAULT_LIMIT

    limit = int(args.limit) if args.limit is not None else DEFAULT_LIMIT
    out_path = Path(args.out)
    prior = args.prior_snapshot
    if prior is None and out_path.is_file():
        prior = out_path

    # Resolve FX once; prefer committed API snapshot as fallback even when
    # --out points elsewhere or is about to be overwritten.
    prior_fx = ROOT / "api" / "data" / "jobs.snapshot.json"
    fx_prior = prior if prior is not None else (
        prior_fx if prior_fx.is_file() else None
    )
    fx = resolve_export_usd_to_cad(
        prior_snapshot_path=Path(fx_prior) if fx_prior else None
    )

    if args.jobs_json is not None:
        jobs = json.loads(Path(args.jobs_json).read_text(encoding="utf-8"))
        if not isinstance(jobs, list):
            print("jobs-json must be a list", file=sys.stderr)
            return 1
    else:
        from jobseek.config_loader import Settings
        from jobseek.db.store import Database
        from jobseek.public_shortlist.export import load_jobs_from_db

        settings = Settings.from_env()
        db_path = Path(args.db) if args.db else settings.db_path
        db = Database(db_path)
        try:
            jobs = load_jobs_from_db(db)
        finally:
            db.close()

    snapshot = build_api_snapshot(
        jobs,
        limit=limit,
        max_age_days=int(args.max_age_days),
        prior_snapshot_path=prior,
        usd_to_cad=fx.rate,
        usd_to_cad_date=fx.date,
        usd_to_cad_source=fx.source,
    )
    meta = write_api_snapshot(snapshot, Path(args.out))
    # Also mirror under site for Pages-hosted openapi consumers who want a static copy.
    mirror = ROOT / "site" / "api-dataset.json"
    # Strip bulky excerpts from the Pages mirror to keep GH Pages lean; Worker uses full file.
    lean = dict(snapshot)
    lean_jobs = []
    for j in snapshot.get("jobs") or []:
        row = dict(j)
        row.pop("description_excerpt", None)
        lean_jobs.append(row)
    lean["jobs"] = lean_jobs
    lean["note"] = (
        "Lean mirror without description excerpts. Full snapshots are served by api.githired.ca."
    )
    write_api_snapshot(lean, mirror)
    print(
        json.dumps(
            {
                **meta,
                "mirror": str(mirror),
                "usd_to_cad": fx.rate,
                "usd_to_cad_source": fx.source,
                "usd_to_cad_date": fx.date,
            },
            indent=2,
        )
    )
    return 0 if int(snapshot.get("count") or 0) > 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
