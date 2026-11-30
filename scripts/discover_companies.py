#!/usr/bin/env python3
"""Review candidate Canadian tech employers without enabling them.

Reads a seed YAML (names + careers URLs), detects ATS / board tokens, optionally
probes for Canada-eligible track-matched jobs, and writes a research review file.

Never modifies ``config/companies.yaml``. Not scheduled in GitHub Actions.

Usage:
  python3 scripts/discover_companies.py \\
    --seed registry/research/company_seed.example.yaml \\
    --out registry/research/company_candidates.yaml

  python3 scripts/discover_companies.py --seed path/to/seeds.yaml --no-probe
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jobseek.companies.candidate_review import (  # noqa: E402
    DEFAULT_OUT,
    load_seed_file,
    run_candidate_review,
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "Detect ATS boards for candidate Canadian tech employers and write a "
            "review file. Does not enable companies in config/companies.yaml."
        )
    )
    ap.add_argument(
        "--seed",
        type=Path,
        required=True,
        help="YAML seed file (candidates: [{name, careers_url}, ...])",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help=f"Review output path (default: {DEFAULT_OUT})",
    )
    ap.add_argument(
        "--no-probe",
        action="store_true",
        help="Detect ATS/token only; skip fetching job listings",
    )
    ap.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional cap on how many seed rows to review",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        help="Print summary JSON to stdout",
    )
    args = ap.parse_args(argv)

    seed_path = args.seed.expanduser().resolve()
    if not seed_path.is_file():
        raise SystemExit(f"seed file not found: {seed_path}")

    seeds = load_seed_file(seed_path)
    if not seeds:
        raise SystemExit(f"no candidates in seed file: {seed_path}")

    summary = run_candidate_review(
        seeds,
        out_path=args.out.expanduser().resolve(),
        probe=not args.no_probe,
        limit=args.limit,
    )
    # Strip bulky candidate bodies from CLI summary unless --json wants them.
    printable = {
        "ok": summary.get("ok"),
        "out": summary.get("out"),
        "reviewed": summary.get("reviewed"),
        "recommend_enable": summary.get("recommend_enable"),
    }
    if args.json:
        printable["candidates"] = summary.get("candidates")
    print(json.dumps(printable, indent=2, ensure_ascii=False))
    return 0 if summary.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
