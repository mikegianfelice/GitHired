"""githired / jobseek CLI.

Resume drafting and application submission stay behind explicit user approval.
`prepare` only prints a briefing; it never drafts or submits.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from jobseek.adapters.linkedin_compliant import import_alert_file
from jobseek.config_loader import Settings, load_dotenv, load_profile, load_search, load_companies
from jobseek.db.store import Database
from jobseek.digest.build import build_digest, render_digest_markdown
from jobseek.discover import run_discover
from jobseek.enrich import run_enrich
from jobseek.email.send import send_digest_email
from jobseek.logging_util import setup_logging
from jobseek.paths import ROOT, config_dir, db_path, packaged_defaults_dir, seen_jobs_path, tracker_path
from jobseek.rank.scorer import score_job


def _prog_name() -> str:
    base = Path(sys.argv[0]).name if sys.argv else "githired"
    if "jobseek" in base:
        return "jobseek"
    return "githired"


def _db(settings: Settings) -> Database:
    return Database(settings.db_path)


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def cmd_discover(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    db = _db(settings)
    try:
        if args.import_tracker or True:
            # Always refresh applications from tracker when present
            n = db.import_tracker_csv(tracker_path())
            if args.import_tracker:
                print(json.dumps({"imported_tracker_rows": n}))
        mode = getattr(args, "mode", None) or "standard"
        summary = run_discover(
            db,
            settings=settings,
            detect_unknown=not args.no_detect,
            mode=mode,
            force_refresh_descriptions=bool(getattr(args, "force_refresh_descriptions", False)),
        )
        summary["enrichment"] = db.count_enrichment_by_status()
        summary["hint"] = (
            f"Listing discovery finished (list-only). Next: "
            f"`{_prog_name()} enrich` for Workday descriptions, then "
            f"`{_prog_name()} rank` and `{_prog_name()} jobs`. "
            f"Or `{_prog_name()} refresh` to run discover→enrich→rank."
        )
        summary["next"] = [
            f"{_prog_name()} enrich",
            f"{_prog_name()} rank",
            f"{_prog_name()} jobs",
            f"{_prog_name()} digest",
        ]
        # Human-readable source warnings (LinkedIn free index / empty boards).
        friendly: list[str] = []
        for w in summary.get("warnings") or []:
            ws = str(w)
            if "duckduckgo" in ws.casefold() or "linkedin" in ws.casefold() and "202" in ws:
                friendly.append(
                    "LinkedIn free web search is unavailable right now (optional). "
                    "ATS boards still work. Import LinkedIn email alerts with the "
                    "linkedin_alert_import source, or set SERPAPI_KEY for paid index search."
                )
            elif "empty board" in ws.casefold():
                friendly.append(f"Source note: {ws}")
            else:
                friendly.append(ws)
        if friendly:
            # Dedupe while preserving order
            seen: set[str] = set()
            summary["warnings_human"] = []
            for msg in friendly:
                if msg not in seen:
                    seen.add(msg)
                    summary["warnings_human"].append(msg)
        _print_json(summary)
        # Board failures are warnings; nonzero only when summary.errors is set
        # (e.g. all boards failed and nothing fetched).
        return 0 if summary.get("ok", not summary.get("errors")) else 1
    finally:
        db.close()


def cmd_rank(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    db = _db(settings)
    search = load_search()
    profile = load_profile()
    from jobseek.filters.tracks import title_matches_selected_tracks
    from jobseek.profile_util import profile_warnings
    from jobseek.rank.scorer import STAGE1_MODELS

    use_llm = bool(args.llm) or settings.rank_llm
    provisional = bool(getattr(args, "provisional", False))
    if provisional and use_llm:
        _err("error: --provisional cannot be combined with --llm")
        return 2
    score_kind = "provisional" if provisional else ("llm" if use_llm else "deterministic")
    current_model = None if (use_llm or provisional) else STAGE1_MODELS
    # Default: score all unscored / stale track-relevant jobs in bounded batches.
    # Explicit --limit still caps total persisted scores this run.
    user_limit = args.limit  # None → unbounded
    batch_size = 250
    rank_t0 = time.monotonic()
    try:
        load_t0 = time.monotonic()
        db.import_tracker_csv(tracker_path())
        warn = profile_warnings(profile)
        for w in warn:
            _err(f"warning: {w}")

        def _title_priority(job: dict[str, Any]) -> int:
            return 2 if title_matches_selected_tracks(
                job.get("title") or "", search, job=job
            ) else 0

        from jobseek.rank.fingerprint import scoring_fingerprint

        fp = None if use_llm else scoring_fingerprint(search, profile)
        pending = db.count_jobs_needing_score(
            re_rank=bool(args.re_rank),
            score_kind=score_kind,
            current_model=current_model,
            config_fingerprint=fp,
            require_complete=False if provisional else True,
        )
        load_s = round(time.monotonic() - load_t0, 2)
        _err(
            f"rank: {pending} job(s) need scoring "
            f"(fingerprint={fp or 'n/a'}, re_rank={bool(args.re_rank)}, "
            f"load_s={load_s})"
        )
        if pending == 0 and not args.re_rank:
            counts = db.count_scored_by_eligibility(score_kind=score_kind)
            _print_json(
                {
                    "scored": 0,
                    "skipped": "unchanged",
                    "pending": 0,
                    "config_fingerprint": fp,
                    "score_kind": score_kind,
                    "timing": {
                        "total_s": round(time.monotonic() - rank_t0, 2),
                        "load_s": load_s,
                        "score_s": 0.0,
                        "persist_s": 0.0,
                    },
                    "eligibility_counts": counts,
                    "hint": (
                        f"Nothing to rescore — config and descriptions unchanged. "
                        f"Use `{_prog_name()} rank --re-rank` for a full rescore."
                    ),
                }
            )
            return 0

        results: list[dict[str, Any]] = []
        persisted = 0
        skipped_tracked = 0
        score_s = 0.0
        persist_s = 0.0
        select_s = 0.0
        # One SQL fetch for the full worklist — repeated jobs_needing_score queries
        # previously dominated wall-clock (~35s of a 41s rank of ~9k jobs).
        fetch_cap = pending if user_limit is None else min(pending, user_limit)
        if args.re_rank and user_limit is not None:
            fetch_cap = user_limit
        elif args.re_rank:
            fetch_cap = max(pending, batch_size)
        st_sel = time.monotonic()
        worklist = db.jobs_needing_score(
            limit=max(fetch_cap, 1) if fetch_cap else 0,
            re_rank=bool(args.re_rank),
            score_kind=score_kind,
            current_model=current_model,
            config_fingerprint=fp,
            title_priority=_title_priority,
            pool_size=max(fetch_cap * 2, fetch_cap + 100, 500) if fetch_cap else 500,
            require_complete=False if provisional else True,
        ) if fetch_cap else []
        select_s = time.monotonic() - st_sel
        _err(f"rank: selected {len(worklist)} job(s) in {select_s:.2f}s")
        for offset in range(0, len(worklist), batch_size):
            jobs = worklist[offset : offset + batch_size]
            if user_limit is not None and persisted >= user_limit:
                break
            batch_persisted = 0
            for job in jobs:
                if db.should_skip_recommendation(job["company"], job["title"]):
                    skipped_tracked += 1
                    results.append({"id": job["id"], "skipped": "tracked_application"})
                    continue
                st = time.monotonic()
                scored = score_job(
                    job,
                    search_cfg=search,
                    profile=profile,
                    settings=settings,
                    use_llm=use_llm,
                )
                score_s += time.monotonic() - st
                hard = scored.hard_filter.to_dict() if scored.hard_filter else None
                kind = scored.score_kind
                model_name = scored.model
                elig = scored.hard_filter.eligibility if scored.hard_filter else None
                verdict = scored.hard_filter.verdict if scored.hard_filter else None
                if provisional:
                    kind = "provisional"
                    model_name = f"provisional/{scored.model}"
                    if hard is None:
                        hard = {
                            "verdict": "FLAG",
                            "eligibility": "UNCERTAIN",
                            "reasons": ["provisional: awaiting enrichment"],
                            "evidence": [],
                        }
                    else:
                        hard = dict(hard)
                        hard["eligibility"] = "UNCERTAIN"
                        hard["verdict"] = "FLAG"
                        ev = list(hard.get("evidence") or [])
                        ev.append("provisional: full description not yet enriched")
                        hard["evidence"] = ev
                    elig = "UNCERTAIN"
                    verdict = "FLAG"
                pt = time.monotonic()
                db.save_score(
                    job["id"],
                    overall=scored.overall,
                    scores=scored.scores,
                    hard_filter=hard,
                    strengths=scored.strengths,
                    gaps=scored.gaps,
                    salary_alignment=scored.salary_alignment,
                    rejection_reasons=scored.rejection_reasons,
                    evidence=scored.evidence,
                    model=model_name,
                    description_hash=job.get("description_hash") or "",
                    score_kind=kind,
                    config_fingerprint=fp,
                )
                persist_s += time.monotonic() - pt
                persisted += 1
                batch_persisted += 1
                results.append(
                    {
                        "id": job["id"],
                        "company": job["company"],
                        "title": job["title"],
                        "overall": scored.overall,
                        "score_kind": kind,
                        "verdict": verdict,
                        "eligibility": elig,
                        "model": model_name,
                    }
                )
            _err(
                f"rank progress: scored={persisted}/{pending or '?'} "
                f"batch={batch_persisted} elapsed_s={time.monotonic() - rank_t0:.1f}"
            )
            if user_limit is not None and persisted >= user_limit:
                break

        companies = sorted({r.get("company") for r in results if r.get("company")})
        counts = db.count_scored_by_eligibility(score_kind=score_kind)
        total_s = round(time.monotonic() - rank_t0, 2)
        _print_json(
            {
                "scored": persisted,
                "skipped_tracked": skipped_tracked,
                "pending_at_start": pending,
                "reported": len(results),
                "config_fingerprint": fp,
                "score_kind": score_kind,
                "timing": {
                    "total_s": total_s,
                    "load_s": load_s,
                    "select_s": round(select_s, 2),
                    "score_s": round(score_s, 2),
                    "persist_s": round(persist_s, 2),
                },
                "model": (
                    list(current_model) if current_model is not None else score_kind
                ),
                "profile_warnings": warn,
                "companies_in_batch": companies,
                "eligibility_counts": counts,
                "next": [
                    f"{_prog_name()} jobs",
                    f"{_prog_name()} jobs --eligibility uncertain",
                    f"{_prog_name()} digest",
                ],
                "hint": (
                    f"Next: `{_prog_name()} jobs` shows confirmed geographically "
                    f"compatible matches only. "
                    f"Use `{_prog_name()} jobs --eligibility uncertain` to inspect "
                    "unverified Canada eligibility without padding the main shortlist."
                ),
                "results": results,
            }
        )
        return 0
    finally:
        db.close()


def cmd_digest(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    db = _db(settings)
    try:
        digest = build_digest(db, since=args.since)
        text = render_digest_markdown(digest)
        if args.json:
            _print_json(digest)
        else:
            print(text)
        if args.save:
            ids = [int(j["id"]) for j in digest.get("jobs") or []]
            db.save_digest(ids, emailed=False)
        return 0
    finally:
        db.close()


def cmd_email_digest(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    db = _db(settings)
    try:
        digest = build_digest(db, since=args.since)
        text = render_digest_markdown(digest)
        result = send_digest_email(text, settings=settings)
        ids = [int(j["id"]) for j in digest.get("jobs") or []]
        db.save_digest(ids, emailed=True)
        _print_json({"digest_count": digest["count"], "email": result})
        return 0
    finally:
        db.close()


def cmd_companies(args: argparse.Namespace) -> int:
    """Dispatch nested `githired companies …` subcommands."""
    load_dotenv()
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    action = getattr(args, "companies_command", None)
    db = _db(settings)
    try:
        if action == "discover":
            from jobseek.companies.discover import run_companies_discover

            summary = run_companies_discover(
                db, settings=settings, validate=not args.no_validate
            )
            _print_json(summary)
            return 0 if summary.get("ok", True) else 1

        if action == "validate":
            from jobseek.companies.discover import COMPANY_ADAPTERS
            from jobseek.companies.registry import load_local_overrides, load_merged_companies
            from jobseek.companies.validate import run_validate

            search = load_search()
            cd = search.get("company_discovery") or {}
            companies = load_merged_companies(
                db_rows=db.list_companies(),
                overrides=load_local_overrides(),
            )
            if args.ats:
                companies = [c for c in companies if (c.get("ats") or "").lower() == args.ats.lower()]
            if args.status:
                companies = [
                    c for c in companies if (c.get("validation_status") or "") == args.status
                ]
            summary = run_validate(
                db,
                companies,
                adapters=COMPANY_ADAPTERS,
                force=bool(args.force),
                auto_enable=bool(cd.get("auto_enable_validated", True)),
                transient_cooldown_days=int(cd.get("transient_cooldown_days") or 7),
            )
            _print_json(summary)
            return 0

        if action == "list":
            rows = db.list_companies(
                ats=args.ats,
                status=args.status,
                enabled=None if args.enabled is None else args.enabled == "true",
            )
            if args.json:
                _print_json(rows)
                return 0
            for c in rows:
                en = "on" if c.get("enabled") else "off"
                ex = " EXCLUDED" if c.get("excluded") else ""
                print(
                    f"  [{en}]{ex} {c['name']}: {c.get('ats')}/{c.get('board_token')} "
                    f"status={c.get('validation_status')} "
                    f"source={c.get('discovery_source') or c.get('source')} "
                    f"failures={c.get('failure_count') or 0}"
                )
            print(f"\n{len(rows)} companies")
            return 0

        if action == "stats":
            stats = db.company_stats()
            _print_json(stats)
            return 0

        if action == "export":
            from jobseek.companies.registry import company_to_community_export

            rows = db.list_companies()
            if args.validated:
                rows = [r for r in rows if r.get("validation_status") in ("ok", "empty")]
            doc = {
                "version": 1,
                "companies": [company_to_community_export(r) for r in rows],
            }
            import yaml

            text = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
            if args.out:
                Path(args.out).write_text(text, encoding="utf-8")
                print(json.dumps({"wrote": args.out, "count": len(doc["companies"])}))
            else:
                print(text)
            return 0

        if action == "import":
            from jobseek.companies.domain_util import canonical_domain
            from jobseek.companies.registry import parse_community_document, validate_community_shape

            path = Path(args.path)
            companies = parse_community_document(path.read_text(encoding="utf-8"))
            errors = validate_community_shape(companies)
            if errors:
                _print_json({"ok": False, "errors": errors})
                return 1
            n = 0
            for company in companies:
                db.upsert_company(
                    name=str(company["name"]),
                    careers_url=company.get("careers_url"),
                    ats=company.get("ats") or "unknown",
                    board_token=company.get("board_token"),
                    validation_status=company.get("validation_status") or "unvalidated",
                    notes=company.get("notes"),
                    enabled=False,
                    source="community",
                    domain=company.get("domain")
                    or canonical_domain(str(company.get("careers_url") or "")),
                    discovery_source="community",
                    last_validated_at=company.get("last_validated_at"),
                )
                n += 1
            _print_json({"ok": True, "imported": n})
            return 0

        _err(f"unknown companies command: {action}")
        return 2
    finally:
        db.close()



def cmd_enrich(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    db = _db(settings)
    try:
        def _progress(msg: str) -> None:
            _err(msg)

        summary = run_enrich(
            db,
            settings=settings,
            mode=getattr(args, "mode", None) or "standard",
            limit=getattr(args, "limit", None),
            workers=getattr(args, "workers", None),
            time_budget_s=getattr(args, "budget", None),
            force_refresh=bool(getattr(args, "force_refresh", False)),
            progress=_progress,
        )
        summary["next"] = [
            f"{_prog_name()} rank",
            f"{_prog_name()} jobs",
            f"{_prog_name()} enrich  # resume if queue remains",
        ]
        pending = int((summary.get("queue_after") or {}).get("pending") or 0)
        processing = int((summary.get("queue_after") or {}).get("processing") or 0)
        failed = int((summary.get("queue_after") or {}).get("failed") or 0)
        if pending or failed or processing:
            summary["hint"] = (
                f"Enrichment batch done. Queue still has pending={pending} "
                f"failed={failed} processing={processing}. Re-run "
                f"`{_prog_name()} enrich` to continue, then `{_prog_name()} rank`."
            )
        else:
            summary["hint"] = (
                f"Enrichment complete for this batch. Next: `{_prog_name()} rank` "
                f"then `{_prog_name()} jobs` for confirmed matches."
            )
        _print_json(summary)
        return 0 if summary.get("ok", True) else 1
    finally:
        db.close()


def cmd_refresh(args: argparse.Namespace) -> int:
    """Progressive discover → prioritize → enrich → rank loops (TTF10-aware)."""
    load_dotenv()
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    db = _db(settings)
    report: dict[str, Any] = {"steps": [], "ttf": {}}
    t0 = time.monotonic()
    milestones: dict[str, float | None] = {
        "ttf1_s": None,
        "ttf5_s": None,
        "ttf10_s": None,
        "first_discovered_s": None,
        "first_relevant_discovered_s": None,
        "first_confirmed_s": None,
    }
    try:
        from jobseek.filters.tracks import title_matches_selected_tracks
        from jobseek.rank.fingerprint import scoring_fingerprint
        from jobseek.rank.scorer import STAGE1_MODELS
        from jobseek.ttf import ttf_snapshot

        db.import_tracker_csv(tracker_path())
        mode = getattr(args, "mode", None) or "standard"
        search = load_search()
        profile = load_profile()
        sources = search.get("sources") or {}
        enrich_budget = float(
            getattr(args, "enrich_budget", None)
            or sources.get("enrich_budget_s")
            or (90 if mode == "quick" else 300)
        )
        batch = int(getattr(args, "enrich_limit", None) or sources.get("enrich_batch_size") or 80)
        target = int(getattr(args, "ttf_target", None) or 10)
        min_score = float((search.get("digest") or {}).get("min_score") or 60)

        disc = run_discover(
            db,
            settings=settings,
            detect_unknown=not getattr(args, "no_detect", False),
            mode=mode,
        )
        disc_timing = disc.get("timing") or {}
        # Prefer actual first-persist events from discover (not total duration).
        if disc_timing.get("first_listing_s") is not None:
            milestones["first_discovered_s"] = float(disc_timing["first_listing_s"])
        if disc_timing.get("first_relevant_listing_s") is not None:
            milestones["first_relevant_discovered_s"] = float(
                disc_timing["first_relevant_listing_s"]
            )
        report["discover"] = {
            k: disc.get(k)
            for k in (
                "ok",
                "new",
                "updated",
                "fetched",
                "timing",
                "boards_succeeded",
                "boards_attempted",
                "enrichment",
                "pipeline",
            )
        }
        report["steps"].append("discover")

        enrich_rounds: list[dict[str, Any]] = []
        rank_total = 0
        irrelevant_enriched_before_first = 0
        http_before_first = 0
        saw_confirmed = False
        fp = scoring_fingerprint(search, profile)
        counts_before = db.count_scored_by_eligibility(score_kind="deterministic")

        def _rank_available() -> int:
            nonlocal rank_total
            if getattr(args, "skip_rank", False):
                return 0
            pending = db.count_jobs_needing_score(
                re_rank=False,
                score_kind="deterministic",
                current_model=STAGE1_MODELS,
                config_fingerprint=fp,
                require_complete=True,
            )
            if pending == 0:
                return 0
            jobs = db.jobs_needing_score(
                limit=pending,
                re_rank=False,
                score_kind="deterministic",
                current_model=STAGE1_MODELS,
                config_fingerprint=fp,
                title_priority=lambda j: (
                    2
                    if title_matches_selected_tracks(
                        j.get("title") or "", search, job=j
                    )
                    else 0
                ),
                pool_size=max(pending * 2, 500),
                require_complete=True,
            )
            n = 0
            for job in jobs:
                if db.should_skip_recommendation(job["company"], job["title"]):
                    continue
                scored = score_job(
                    job, search_cfg=search, profile=profile, settings=settings, use_llm=False
                )
                db.save_score(
                    job["id"],
                    overall=scored.overall,
                    scores=scored.scores,
                    hard_filter=scored.hard_filter.to_dict() if scored.hard_filter else None,
                    strengths=scored.strengths,
                    gaps=scored.gaps,
                    salary_alignment=scored.salary_alignment,
                    rejection_reasons=scored.rejection_reasons,
                    evidence=scored.evidence,
                    model=scored.model,
                    description_hash=job.get("description_hash") or "",
                    score_kind=scored.score_kind,
                    config_fingerprint=fp,
                )
                n += 1
            rank_total += n
            return n

        if not getattr(args, "skip_enrich", False):
            deadline = t0 + enrich_budget
            rounds = 0
            while time.monotonic() < deadline:
                remaining = max(5.0, deadline - time.monotonic())
                enr = run_enrich(
                    db,
                    settings=settings,
                    mode=mode,
                    limit=batch,
                    time_budget_s=min(remaining, enrich_budget / 2),
                    progress=lambda m: _err(m),
                )
                enrich_rounds.append(
                    {
                        "claimed": enr.get("claimed"),
                        "enriched": enr.get("enriched"),
                        "failed": enr.get("failed"),
                        "companies": enr.get("companies_in_batch"),
                        "http_requests": enr.get("http_requests"),
                        "prioritized": enr.get("prioritized"),
                    }
                )
                if not saw_confirmed:
                    http_before_first += int(enr.get("http_requests") or 0)
                    irrelevant_enriched_before_first += int(
                        enr.get("claimed_irrelevant") or 0
                    )
                rounds += 1
                scored = _rank_available()
                snap = ttf_snapshot(
                    db,
                    t0=t0,
                    now=time.monotonic(),
                    milestones=milestones,
                    target=target,
                    min_score=min_score,
                )
                if snap["confirmed_matches"] >= 1 and milestones["first_confirmed_s"] is None:
                    milestones["first_confirmed_s"] = snap["elapsed_s"]
                    saw_confirmed = True
                _err(
                    f"refresh: enrich round {rounds} ranked+{scored} "
                    f"confirmed={snap['confirmed_matches']} elapsed_s={snap['elapsed_s']}"
                )
                if snap["confirmed_matches"] >= target:
                    break
                if int(enr.get("claimed") or 0) == 0:
                    break
            report["enrich"] = {
                "rounds": rounds,
                "batches": enrich_rounds,
                "budget_s": enrich_budget,
            }
            report["steps"].append("enrich")
        else:
            _rank_available()

        if not getattr(args, "skip_rank", False):
            _rank_available()
            report["rank"] = {"scored": rank_total, "config_fingerprint": fp}
            if "rank" not in report["steps"]:
                report["steps"].append("rank")

        snap = ttf_snapshot(
            db,
            t0=t0,
            now=time.monotonic(),
            milestones=milestones,
            target=target,
            min_score=min_score,
        )
        report["ttf"] = {
            **snap,
            "first_discovered_s": milestones.get("first_discovered_s"),
            "first_relevant_discovered_s": milestones.get("first_relevant_discovered_s"),
            "first_confirmed_s": milestones.get("first_confirmed_s"),
            "http_before_first_confirmed": http_before_first if saw_confirmed else None,
            "irrelevant_enriched_before_first_confirmed": (
                irrelevant_enriched_before_first if saw_confirmed else None
            ),
        }
        counts = db.count_scored_by_eligibility(score_kind="deterministic")
        report["eligibility_counts"] = counts
        report["eligibility_transitions"] = {
            "before": {
                k: int(counts_before.get(k) or 0)
                for k in ("ELIGIBLE", "UNCERTAIN", "INELIGIBLE", "confirmed")
            },
            "after": {
                k: int(counts.get(k) or 0)
                for k in ("ELIGIBLE", "UNCERTAIN", "INELIGIBLE", "confirmed")
            },
            "delta_confirmed": int(counts.get("confirmed") or 0)
            - int(counts_before.get("confirmed") or 0),
            "delta_uncertain": int(counts.get("UNCERTAIN") or 0)
            - int(counts_before.get("UNCERTAIN") or 0),
            "delta_eligible": int(counts.get("ELIGIBLE") or 0)
            - int(counts_before.get("ELIGIBLE") or 0),
            "delta_ineligible": int(counts.get("INELIGIBLE") or 0)
            - int(counts_before.get("INELIGIBLE") or 0),
        }
        report["ok"] = bool(report.get("discover", {}).get("ok", True))
        confirmed = int(counts.get("confirmed") or snap["confirmed_matches"])
        if confirmed >= target:
            report["hint"] = (
                f"Refresh ready: {confirmed} confirmed matches "
                f"(TTF10≈{milestones.get('ttf10_s')}s). Run `{_prog_name()} jobs`."
            )
        elif confirmed == 0:
            report["hint"] = (
                "No confirmed matches found — constraints may be too restrictive, "
                "or enrichment/ranking still needs more budget. "
                f"Try `{_prog_name()} enrich` then `{_prog_name()} rank`."
            )
        else:
            report["hint"] = (
                f"Only {confirmed} confirmed matches found so far. "
                f"Re-run `{_prog_name()} enrich` then `{_prog_name()} rank`, "
                f"or `{_prog_name()} refresh` with a larger enrich budget."
            )
        _print_json(report)
        return 0 if report.get("ok") else 1
    finally:
        db.close()



def cmd_run_daily(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    db = _db(settings)
    report: dict = {}
    use_llm = bool(getattr(args, "llm", False)) or settings.rank_llm
    try:
        db.import_tracker_csv(tracker_path())
        if getattr(args, "companies", False):
            from jobseek.companies.discover import run_companies_discover

            report["companies"] = run_companies_discover(db, settings=settings)
        report["discover"] = run_discover(db, settings=settings)
        report["enrich"] = run_enrich(
            db,
            settings=settings,
            mode="standard",
            progress=lambda m: _err(m) if not args.quiet else None,
        )
        search = load_search()
        profile = load_profile()
        score_kind = "llm" if use_llm else "deterministic"
        from jobseek.rank.scorer import STAGE1_MODELS
        from jobseek.rank.fingerprint import scoring_fingerprint
        fp = None if use_llm else scoring_fingerprint(search, profile)
        jobs = db.jobs_needing_score(
            limit=args.limit,
            re_rank=False,
            score_kind=score_kind,
            current_model=None if use_llm else STAGE1_MODELS,
            config_fingerprint=fp,
        )
        ranked = 0
        for job in jobs:
            if db.should_skip_recommendation(job["company"], job["title"]):
                continue
            scored = score_job(
                job, search_cfg=search, profile=profile, settings=settings, use_llm=use_llm
            )
            db.save_score(
                job["id"],
                overall=scored.overall,
                scores=scored.scores,
                hard_filter=scored.hard_filter.to_dict() if scored.hard_filter else None,
                strengths=scored.strengths,
                gaps=scored.gaps,
                salary_alignment=scored.salary_alignment,
                rejection_reasons=scored.rejection_reasons,
                evidence=scored.evidence,
                model=scored.model,
                description_hash=job.get("description_hash") or "",
                score_kind=scored.score_kind,
                config_fingerprint=fp,
            )
            ranked += 1
        report["ranked"] = ranked
        report["score_kind"] = score_kind
        digest = build_digest(db)
        report["digest_count"] = digest["count"]
        text = render_digest_markdown(digest)
        emailed = False
        if args.email:
            try:
                report["email"] = send_digest_email(text, settings=settings)
                emailed = True
            except Exception as exc:  # noqa: BLE001
                report["email_error"] = str(exc)
                try:
                    send_digest_email(
                        f"{_prog_name()} run-daily failure alert:\n{exc}\n\nReport:\n{json.dumps(report, default=str)}",
                        subject=f"{_prog_name()} failure alert",
                        settings=settings,
                    )
                except Exception:
                    pass
        ids = [int(j["id"]) for j in digest.get("jobs") or []]
        db.save_digest(ids, emailed=emailed)
        if not args.quiet:
            print(text)
        _print_json(report)
        return 0 if not report.get("discover", {}).get("errors") else 1
    finally:
        db.close()


def cmd_prepare(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    db = _db(settings)
    try:
        job = db.get_job(args.job_id)
        if not job:
            _err(f"job {args.job_id} not found")
            return 1
        print("# Prepare (approval required before /apply)\n")
        print(f"- Company: {job['company']}")
        print(f"- Title: {job['title']}")
        print(f"- URL: {job['url']}")
        print(f"- Location: {job.get('location_raw')}")
        print(f"- Source: {job.get('source')}")
        print()
        print("Next steps (manual approval):")
        print("  1. Review the posting at the URL above")
        print(f"  2. In Cursor/Claude run: /apply {job['url']}")
        print("  3. Confirm drafting when asked; submit the application yourself")
        if args.approve:
            print()
            print(
                "NOTE: --approve only acknowledges you intend to proceed; "
                "no documents were generated and nothing was submitted."
            )
        return 0
    finally:
        db.close()


def cmd_import_alerts(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    db = _db(settings)
    try:
        path = Path(args.path)
        result = import_alert_file(path)
        new = updated = 0
        for job in result.jobs:
            _id, is_new = db.upsert_job(job)
            if is_new:
                new += 1
            else:
                updated += 1
        _print_json(
            {
                "path": str(path),
                "parsed": len(result.jobs),
                "new": new,
                "updated": updated,
                "errors": result.errors,
            }
        )
        return 0 if not result.errors else 1
    finally:
        db.close()


def cmd_import_seen(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    db = _db(settings)
    try:
        path = Path(args.path) if args.path else seen_jobs_path()
        n = db.import_seen_jobs_json(path)
        _print_json({"imported": n, "path": str(path)})
        return 0
    finally:
        db.close()


def cmd_migrate(args: argparse.Namespace) -> int:
    """Import legacy seen_jobs.json + tracker CSV into SQLite."""
    load_dotenv()
    settings = Settings.from_env()
    db = _db(settings)
    try:
        seen = Path(args.seen) if args.seen else seen_jobs_path()
        tracker = Path(args.tracker) if args.tracker else tracker_path()
        n_seen = db.import_seen_jobs_json(seen)
        n_tracker = db.import_tracker_csv(tracker)
        n_companies = db.seed_companies_from_yaml(load_companies())
        _print_json(
            {
                "imported_seen_jobs": n_seen,
                "imported_tracker_rows": n_tracker,
                "seeded_companies": n_companies,
                "db": str(settings.db_path),
            }
        )
        return 0
    finally:
        db.close()


def cmd_sync_application(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    db = _db(settings)
    try:
        db.sync_application(args.company, args.role, args.status, args.notes or "")
        # Optionally append to tracker CSV for legacy agent compatibility
        if args.write_tracker:
            path = tracker_path()
            header = "date,company,role,status,cv_file,cover_letter_file,source,notes\n"
            if not path.is_file():
                path.write_text(header, encoding="utf-8")
            from datetime import date

            notes = (args.notes or "").replace(",", " ").replace("\n", " ")
            with path.open("a", encoding="utf-8") as fh:
                fh.write(
                    f"{date.today().isoformat()},{args.company},{args.role},{args.status},,,,cli,{notes}\n"
                )
        _print_json(
            {"company": args.company, "role": args.role, "status": args.status, "ok": True}
        )
        return 0
    finally:
        db.close()


def cmd_showcase_readme(args: argparse.Namespace) -> int:
    """Refresh the README Top Paying Jobs section from SQLite or a snapshot."""
    load_dotenv()
    settings = Settings.from_env()
    setup_logging(settings.log_level)
    from jobseek.showcase.refresh import apply_snapshot_to_readme, refresh_readme

    readme = Path(args.readme).expanduser().resolve() if args.readme else ROOT / "README.md"
    snapshot = (
        Path(args.snapshot).expanduser().resolve()
        if args.snapshot
        else ROOT / "docs" / "showcase" / "top_paying_snapshot.json"
    )

    if args.from_snapshot:
        try:
            changed = apply_snapshot_to_readme(readme, snapshot)
        except ValueError as exc:
            _err(f"error: {exc}")
            return 1
        _print_json({"ok": True, "wrote_readme": changed, "source": "snapshot", "snapshot": str(snapshot)})
        return 0

    db = _db(settings)
    try:
        result = refresh_readme(
            readme_path=readme,
            snapshot_path=snapshot,
            db=db,
            limit=int(args.limit),
            max_age_days=int(args.max_age_days),
            allow_empty_overwrite=bool(args.allow_empty),
        )
    finally:
        db.close()
    _print_json(result)
    return 0 if result.get("ok") else 1


def cmd_jobs(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    db = _db(settings)
    try:
        elig = getattr(args, "eligibility", "eligible") or "eligible"
        elig_norm = elig.strip().upper()
        if elig_norm in ("ELIGIBLE", "CONFIRMED", "MATCH", "MATCHES"):
            elig_norm = "ELIGIBLE"
        elif elig_norm in ("UNCERTAIN", "FLAG", "UNVERIFIED"):
            elig_norm = "UNCERTAIN"
        elif elig_norm in ("INELIGIBLE", "REJECTED", "FAIL"):
            elig_norm = "INELIGIBLE"
        elif elig_norm in ("ALL", "*", "ANY"):
            elig_norm = "ALL"
        rows = db.list_jobs(
            min_score=args.min_score,
            status=args.status,
            limit=args.limit,
            score_kind=args.score_kind,
            eligibility=elig_norm,
            require_complete=not bool(getattr(args, "include_incomplete", False)),
        )
        counts = db.count_scored_by_eligibility(
            score_kind=args.score_kind or "deterministic",
            min_score=args.min_score,
        )
        from jobseek.uncertainty import classify_uncertainty, uncertainty_counts

        confirmed = int(counts.get("confirmed") or 0)
        geo_eligible = int(counts.get("ELIGIBLE") or 0)
        uncertain = int(counts.get("relevant_uncertain") or counts.get("UNCERTAIN") or 0)
        hard_fail_geo = int(counts.get("geo_eligible_hard_fail") or 0)
        if elig_norm == "UNCERTAIN":
            for row in rows:
                row["uncertainty"] = classify_uncertainty(row)
        summary = {
            "count": len(rows),
            "eligibility": elig_norm,
            "confirmed_matches": confirmed,
            "geo_eligible": geo_eligible,
            "geo_eligible_hard_fail": hard_fail_geo,
            "uncertain_opportunities": uncertain,
            "irrelevant": int(counts.get("irrelevant") or 0),
            "eligibility_counts": counts,
            "jobs": rows,
        }
        if elig_norm == "UNCERTAIN":
            summary["uncertainty_breakdown"] = uncertainty_counts(rows)
            enrichable_n = sum(
                1 for r in rows if (r.get("uncertainty") or {}).get("enrichable")
            )
            summary["enrichable_uncertain"] = enrichable_n
            summary["next_actions"] = [
                f"{_prog_name()} enrich --mode standard",
                f"{_prog_name()} rank",
                f"{_prog_name()} jobs",
            ]
        if elig_norm == "ELIGIBLE":
            summary["next"] = f"{_prog_name()} jobs --eligibility uncertain"
            relevant_u = int(counts.get("relevant_uncertain") or 0)
            irrelevant = int(counts.get("irrelevant") or counts.get("IRRELEVANT") or 0)
            summary["relevant_uncertain"] = relevant_u
            summary["irrelevant"] = irrelevant
            parts = [
                f"Found {confirmed} confirmed match{'es' if confirmed != 1 else ''}."
            ]
            if hard_fail_geo:
                parts.append(
                    f"{hard_fail_geo} Canada-eligible role(s) failed other hard filters "
                    "(e.g. salary below floor) and are excluded."
                )
            if relevant_u:
                parts.append(
                    f"{relevant_u} relevant role(s) have unverified Canadian eligibility "
                    f"(run `{summary['next']}`)."
                )
            if irrelevant:
                parts.append(
                    f"{irrelevant} scored role(s) are off-track for your selected titles "
                    "(not Canada-eligibility issues)."
                )
            summary["message"] = " ".join(parts)

        if args.json:
            _print_json(summary)
            return 0
        if elig_norm == "ELIGIBLE":
            print(
                f"Found {confirmed} confirmed match"
                f"{'es' if confirmed != 1 else ''}."
            )
            relevant_u = int(counts.get("relevant_uncertain") or 0)
            irrelevant = int(counts.get("irrelevant") or counts.get("IRRELEVANT") or 0)
            if hard_fail_geo:
                print(
                    f"{hard_fail_geo} Canada-eligible role(s) failed other hard filters "
                    "(e.g. salary below floor) and are excluded from the confirmed shortlist."
                )
            if relevant_u:
                print(
                    f"{relevant_u} relevant role(s) still have unverified Canadian "
                    f"eligibility. Run `{_prog_name()} jobs --eligibility uncertain`."
                )
            if irrelevant:
                print(
                    f"{irrelevant} scored role(s) are off-track for your selected titles "
                    "(not Canada-eligibility issues)."
                )
            print()
        elif elig_norm == "UNCERTAIN":
            relevant_u = int(counts.get("relevant_uncertain") or 0)
            print(
                f"Showing relevant roles with ambiguous Canadian eligibility "
                f"({len(rows)} listed; {relevant_u} relevant-uncertain scored)."
            )
            breakdown = summary.get("uncertainty_breakdown") or {}
            if breakdown:
                parts = [f"{k}={v}" for k, v in sorted(breakdown.items()) if k != "not_uncertain"]
                if parts:
                    print("Uncertainty causes: " + ", ".join(parts))
            enrichable_n = int(summary.get("enrichable_uncertain") or 0)
            if enrichable_n:
                print(
                    f"{enrichable_n} may gain evidence from "
                    f"`{_prog_name()} enrich` (incomplete descriptions)."
                )
            print(
                "Off-track titles are classified separately as IRRELEVANT — "
                f"use `{_prog_name()} jobs --eligibility all` to inspect them."
            )
            print()
        if not rows:
            print("No jobs matched this filter.")
            return 0
        for row in rows:
            score = row.get("overall")
            score_s = f"{score:.0f}" if score is not None else "-"
            sal_note = ""
            hf = row.get("hard_filter_json")
            try:
                import json as _json

                hf_d = _json.loads(hf) if isinstance(hf, str) else (hf or {})
            except Exception:
                hf_d = {}
            reasons = list((hf_d or {}).get("reasons") or [])
            for r in reasons:
                if "salary" in r.casefold() or "cad" in r.casefold() or "usd" in r.casefold():
                    sal_note = f" | {r}"
                    break
            if not sal_note:
                sal_note = " | Salary undisclosed / unverified"
            uncertain_why = ""
            if elig_norm == "UNCERTAIN":
                unc = row.get("uncertainty") or classify_uncertainty(row)
                uncertain_why = (
                    f"\n       Why uncertain: {unc.get('summary')}"
                    f"\n       Next: {unc.get('next_action')}"
                )
            print(
                f"[{row['id']}] {score_s:>3}  {row['company']} — {row['title']}\n"
                f"       {row.get('location_raw') or '?'}{sal_note} | {row.get('url')}"
                f"{uncertain_why}"
            )
        if elig_norm == "ELIGIBLE":
            print(f"\nNext: {_prog_name()} prepare <id>  (briefing only; no auto-apply)")
        elif elig_norm == "UNCERTAIN":
            print(
                f"\nNext: `{_prog_name()} enrich` for incomplete descriptions, then "
                f"`{_prog_name()} rank`; or `{_prog_name()} jobs` for confirmed matches only."
            )
        return 0
    finally:
        db.close()


def cmd_sources(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    search = load_search()
    sources = search.get("sources") or {}
    db = _db(settings)
    try:
        companies = db.list_companies()
        if not companies:
            db.seed_companies_from_yaml(load_companies())
            companies = db.list_companies()
        payload = {
            "sources_config": sources,
            "serpapi_configured": bool(settings.serpapi_key),
            "linkedin_mode": "serpapi" if settings.serpapi_key else "free_or_alerts",
            "companies": [
                {
                    "name": c["name"],
                    "ats": c.get("ats"),
                    "board_token": c.get("board_token"),
                    "validation_status": c.get("validation_status"),
                    "last_success_at": c.get("last_success_at"),
                    "enabled": bool(c.get("enabled")),
                    "last_error": c.get("last_error"),
                }
                for c in companies
            ],
        }
        if args.json:
            _print_json(payload)
            return 0
        validated = [c for c in companies if c.get("validation_status") == "ok" and c.get("enabled")]
        invalid = [c for c in companies if c.get("validation_status") == "invalid"]
        inactive = [c for c in companies if not c.get("enabled")]
        unresolved = [
            c
            for c in companies
            if c.get("enabled")
            and c.get("validation_status") not in ("ok", "invalid")
            and (c.get("ats") or "") not in ("greenhouse", "lever", "ashby")
        ]
        print("Discovery sources")
        for k, v in sources.items():
            print(f"  {k}: {'on' if v else 'off'}")
        print(f"  serpapi: {'configured' if settings.serpapi_key else 'not set (free/alerts)'}")
        print(f"\nValidated ({len(validated)}) | Invalid ({len(invalid)}) | "
              f"Unresolved/no-adapter ({len(unresolved)}) | Inactive ({len(inactive)})")
        print(f"\nCompanies ({len(companies)})")
        for c in companies:
            flag = "✓" if c.get("validation_status") == "ok" else c.get("validation_status")
            en = "on" if c.get("enabled") else "off"
            print(
                f"  [{en}] {c['name']}: {c.get('ats')}/{c.get('board_token')} "
                f"status={flag} last_ok={c.get('last_success_at') or '-'}"
            )
        return 0
    finally:
        db.close()


def cmd_salary_coverage(args: argparse.Namespace) -> int:
    """Per-ATS verified / unverified / undisclosed salary coverage."""
    load_dotenv()
    settings = Settings.from_env()
    from jobseek.salary_refresh import salary_coverage_report

    db = Database(settings.db_path)
    try:
        report = salary_coverage_report(db)
    finally:
        db.close()
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    totals = report["totals"]
    print(
        f"Salary coverage — total={totals['total']} verified={totals['verified']} "
        f"unverified={totals['unverified']} undisclosed={totals['undisclosed']}"
    )
    print(f"{'ATS':<16} {'total':>7} {'verified':>9} {'unverified':>11} {'undisclosed':>12} {'pct':>7}")
    for row in report["providers"]:
        print(
            f"{row['ats']:<16} {row['total']:>7} {row['verified']:>9} "
            f"{row['unverified']:>11} {row['undisclosed']:>12} {row['verified_pct']:>6.1f}%"
        )
    return 0


def cmd_salary_refresh(args: argparse.Namespace) -> int:
    """Backfill missing salaries from cached descriptions (optional ATS refetch)."""
    load_dotenv()
    settings = Settings.from_env()
    from jobseek.salary_refresh import refresh_salaries

    db = Database(settings.db_path)
    try:
        result = refresh_salaries(
            db,
            limit=int(args.limit),
            refetch_structured=bool(args.refetch),
            ats=args.ats,
        )
    finally:
        db.close()
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print(
            f"salary-refresh recovered={result['recovered']} "
            f"reparsed={result['reparsed_from_description']} "
            f"refetched={result['refetched_structured']} "
            f"candidates={result['candidates']}"
        )
        before = result["coverage_before"]["totals"]
        after = result["coverage_after"]["totals"]
        print(
            f"verified {before['verified']} → {after['verified']} "
            f"(+{after['verified'] - before['verified']})"
        )
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    from jobseek.setup_wizard import validate_profile_config, validate_search_config

    issues: list[str] = []
    info: dict[str, Any] = {
        "python": sys.version.split()[0],
        "prog": _prog_name(),
        "cwd": str(Path.cwd()),
        "repo_root": str(ROOT),
        "config_dir": str(config_dir()),
        "packaged_defaults": str(packaged_defaults_dir()),
        "db_path": str(settings.db_path),
        "db_exists": settings.db_path.is_file(),
        "tracker_exists": tracker_path().is_file(),
        "seen_jobs_exists": seen_jobs_path().is_file(),
        "keys": {
            "ANTHROPIC_API_KEY": bool(settings.anthropic_api_key),
            "OPENAI_API_KEY": bool(settings.openai_api_key),
            "SERPAPI_KEY": bool(settings.serpapi_key),
        },
        "llm_required_for_rank": False,
    }
    if sys.version_info < (3, 10):
        issues.append(
            f"Python >=3.10 required (found {sys.version.split()[0]}). "
            "On macOS, system python3 is often 3.9 — install Homebrew python@3.11 "
            "and recreate the venv: brew install python@3.11 && python3.11 -m venv .venv"
        )
    try:
        search = load_search()
        info["tracks"] = search.get("tracks")
        info["sources"] = search.get("sources")
        issues.extend(validate_search_config(search))
    except FileNotFoundError as exc:
        issues.append(str(exc))
    except Exception as exc:  # noqa: BLE001 — doctor must surface config errors
        issues.append(f"search.yaml error: {exc}")
    try:
        profile = load_profile()
        issues.extend(validate_profile_config(profile))
    except FileNotFoundError as exc:
        issues.append(str(exc))
    try:
        load_companies()
    except FileNotFoundError as exc:
        issues.append(str(exc))
    db = _db(settings)
    try:
        companies = db.list_companies()
        info["companies_in_db"] = len(companies)
        info["jobs_in_db"] = db._conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE removed_at IS NULL"
        ).fetchone()["n"]
    finally:
        db.close()
    info["issues"] = issues
    info["ok"] = len(issues) == 0
    if args.json:
        _print_json(info)
    else:
        print(f"{_prog_name()} doctor")
        print(f"  Python: {info['python']}")
        print(f"  Config: {info['config_dir']}")
        print(f"  DB: {info['db_path']} ({'exists' if info['db_exists'] else 'missing — will create on first run'})")
        print(f"  Tracks: {', '.join(info.get('tracks') or []) or '(defaults)'}")
        print("  API keys present (values hidden):")
        for k, v in info["keys"].items():
            print(f"    {k}: {'yes' if v else 'no'}")
        print("  Rank LLM required: no (deterministic by default)")
        if issues:
            print("  Issues:")
            for issue in issues:
                print(f"    - {issue}")
            print("  Status: PROBLEMS FOUND")
        else:
            print("  Status: OK")
    return 1 if issues else 0


def cmd_setup(args: argparse.Namespace) -> int:
    """Interactive initial configuration for Canadian engineering search."""
    load_dotenv()
    from jobseek.setup_wizard import (
        apply_answers_to_profile,
        apply_answers_to_search,
        collect_setup_answers,
        dump_profile_yaml,
        dump_search_yaml,
    )

    cfg_target = Path(args.config_dir) if args.config_dir else (Path.cwd() / "config")
    cfg_target.mkdir(parents=True, exist_ok=True)

    defaults = packaged_defaults_dir()
    for name in ("search.yaml", "companies.yaml", "profile.yaml"):
        dest = cfg_target / name
        if dest.exists() and not args.force:
            continue
        src = None
        if defaults is not None and (defaults / name).is_file():
            src = defaults / name
        elif (ROOT / "config" / name).is_file():
            src = ROOT / "config" / name
        if src is not None:
            dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    try:
        answers = collect_setup_answers(
            non_interactive=bool(args.non_interactive),
            tracks=list(args.tracks) if args.tracks else None,
            modes=list(args.modes) if args.modes else None,
            province=getattr(args, "province", None),
            city=getattr(args, "city", None),
            salary_cad=getattr(args, "salary_cad", None),
            skills=list(args.skills) if getattr(args, "skills", None) else None,
            years=getattr(args, "years", None),
            name=getattr(args, "name", None),
            seniority_include=(
                list(args.seniority_include)
                if getattr(args, "seniority_include", None)
                else None
            ),
        )
    except ValueError as exc:
        _err(f"setup error: {exc}")
        return 2

    import yaml

    search_path = cfg_target / "search.yaml"
    search_data = yaml.safe_load(search_path.read_text(encoding="utf-8")) or {}
    search_data = apply_answers_to_search(search_data, answers)
    search_path.write_text(dump_search_yaml(search_data), encoding="utf-8")

    profile_path = cfg_target / "profile.yaml"
    profile_data = yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}
    profile_data = apply_answers_to_profile(profile_data, answers)
    profile_path.write_text(dump_profile_yaml(profile_data), encoding="utf-8")

    env_path = Path.cwd() / ".env"
    if not env_path.exists():
        example = ROOT / ".env.example"
        if example.is_file():
            env_path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            env_path.write_text(
                "# Optional — discovery and deterministic ranking work without keys\n"
                "# ANTHROPIC_API_KEY=\n"
                "# OPENAI_API_KEY=\n"
                "# SERPAPI_KEY=\n"
                "# GITHIRED_RANK_LLM=0\n",
                encoding="utf-8",
            )

    os.environ.setdefault("JOBSEEK_CONFIG_DIR", str(cfg_target.resolve()))
    settings = Settings.from_env()
    if not os.environ.get("JOBSEEK_DB_PATH"):
        local_db = Path.cwd() / "data" / "jobseek.db"
        local_db.parent.mkdir(parents=True, exist_ok=True)
        settings.db_path = local_db

    db = Database(settings.db_path)
    try:
        n_companies = db.seed_companies_from_yaml(load_companies())
        n_seen = db.import_seen_jobs_json(seen_jobs_path())
        n_tracker = db.import_tracker_csv(tracker_path())
    finally:
        db.close()

    result = {
        "config_dir": str(cfg_target.resolve()),
        "country": answers["country"],
        "province": answers["province"],
        "city": answers["city"],
        "tracks": answers["tracks"],
        "location_modes": answers["modes"],
        "salary_cad": answers["salary_cad"],
        "skills_count": len(answers.get("skills") or []),
        "years": answers.get("years"),
        "db": str(settings.db_path),
        "seeded_companies": n_companies,
        "imported_seen_jobs": n_seen,
        "imported_tracker_rows": n_tracker,
        "env": str(env_path),
        "next": [
            f"{_prog_name()} discover",
            f"{_prog_name()} rank",
            f"{_prog_name()} jobs",
            f"{_prog_name()} doctor",
        ],
    }
    _print_json(result)
    return 0


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    prog = prog or _prog_name()
    p = argparse.ArgumentParser(
        prog=prog,
        description="Canada-remote engineering job discovery & ranking (local-first)",
    )
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("setup", help="Interactive initial configuration")
    s.add_argument("--config-dir", default=None)
    s.add_argument("--force", action="store_true", help="Overwrite existing config files")
    s.add_argument("--non-interactive", action="store_true")
    s.add_argument("--tracks", nargs="*", default=None)
    s.add_argument("--modes", nargs="*", default=None)
    s.add_argument("--province", default=None, help="Province code (e.g. ON) or name")
    s.add_argument("--city", default=None)
    s.add_argument("--salary-cad", type=int, default=None, dest="salary_cad")
    s.add_argument("--skills", nargs="*", default=None, help="Primary technical skills")
    s.add_argument("--years", type=int, default=None, help="Years of experience")
    s.add_argument("--name", default=None, help="Candidate display name")
    s.add_argument(
        "--seniority-include",
        nargs="*",
        default=None,
        dest="seniority_include",
        help="Seniority bands to include (e.g. junior mid). Default: mid senior staff principal lead",
    )
    s.set_defaults(func=cmd_setup)

    d = sub.add_parser(
        "discover",
        help="Fetch job listings only (no Workday detail hydration)",
    )
    d.add_argument("--no-detect", action="store_true", help="Skip ATS auto-detect")
    d.add_argument("--import-tracker", action="store_true", help="Print tracker import count")
    d.add_argument(
        "--mode",
        choices=("quick", "standard", "deep"),
        default="standard",
        help=(
            "Listing pace only. quick/standard/deep adjust list budgets. "
            "Descriptions: run `enrich` (or `refresh`)."
        ),
    )
    d.add_argument(
        "--force-refresh-descriptions",
        action="store_true",
        help="Deprecated for discover (list-only); use enrich --force-refresh",
    )
    d.set_defaults(func=cmd_discover)

    def cmd_funnel(args: argparse.Namespace) -> int:
        load_dotenv()
        settings = Settings.from_env()
        db = _db(settings)
        try:
            from jobseek.public_shortlist.export import load_jobs_from_db
            from jobseek.diagnostics.funnel import build_funnel
            jobs = load_jobs_from_db(db)
            report = build_funnel(
                jobs,
                max_age_days=int(args.max_age_days),
            )
        finally:
            db.close()
        if args.output:
            import json as _json
            from pathlib import Path as _Path
            path = _Path(args.output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            _print_json({"ok": True, "path": str(path), "final_after_dedupe": report["totals"]["final_after_dedupe"]})
            return 0
        _print_json(report)
        return 0

    f = sub.add_parser("funnel", help="Diagnostics: gate-by-gate dropoff and samples")
    f.add_argument("--max-age-days", type=int, default=21)
    f.add_argument("--output", default=None, help="Optional JSON output path")
    f.set_defaults(func=cmd_funnel)

    en = sub.add_parser(
        "enrich",
        help="Hydrate Workday descriptions / geo for queued jobs",
    )
    en.add_argument(
        "--mode",
        choices=("quick", "standard", "deep"),
        default="standard",
        help="quick: small batch; standard: daily; deep: stale refresh + larger batch",
    )
    en.add_argument("--limit", type=int, default=None, help="Max jobs to claim this run")
    en.add_argument("--workers", type=int, default=None, help="Company-level enrich workers")
    en.add_argument("--budget", type=float, default=None, dest="budget", help="Wall-clock seconds")
    en.add_argument(
        "--force-refresh",
        action="store_true",
        help="Re-fetch even TTL-fresh complete descriptions",
    )
    en.set_defaults(func=cmd_enrich)

    rf = sub.add_parser(
        "refresh",
        help="Progressive discover → enrich (fair queue) → rank; reports TTF10",
    )
    rf.add_argument("--mode", choices=("quick", "standard", "deep"), default="standard")
    rf.add_argument("--no-detect", action="store_true")
    rf.add_argument("--skip-enrich", action="store_true")
    rf.add_argument("--skip-rank", action="store_true")
    rf.add_argument("--enrich-limit", type=int, default=None, help="Jobs per enrich round")
    rf.add_argument(
        "--enrich-budget",
        type=float,
        default=None,
        dest="enrich_budget",
        help="Wall-clock seconds for progressive enrichment (default: sources.enrich_budget_s)",
    )
    rf.add_argument(
        "--ttf-target",
        type=int,
        default=10,
        dest="ttf_target",
        help="Stop enrichment early once this many confirmed matches exist (default: 10)",
    )
    rf.set_defaults(func=cmd_refresh)

    r = sub.add_parser("rank", help="Deterministic score (optional --llm)")
    r.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Max jobs to score this run (default: all unscored / stale-model jobs, batched)",
    )
    r.add_argument("--re-rank", action="store_true")
    r.add_argument(
        "--llm",
        action="store_true",
        help="Enable optional LLM stage-2 scoring (requires API key)",
    )
    r.add_argument(
        "--provisional",
        action="store_true",
        help=(
            "Score list-only / incomplete jobs as score_kind=provisional "
            "(never confirmed ELIGIBLE; for enrichment prioritization only)"
        ),
    )
    r.set_defaults(func=cmd_rank)

    j = sub.add_parser(
        "jobs",
        help="List confirmed shortlist (default: ELIGIBLE only; never pads with UNCERTAIN)",
    )
    j.add_argument("--min-score", type=float, default=None)
    j.add_argument("--status", default=None)
    j.add_argument("--limit", type=int, default=25)
    j.add_argument(
        "--score-kind",
        default="deterministic",
        choices=["deterministic", "llm", "hard_filter", "provisional"],
    )
    j.add_argument(
        "--include-incomplete",
        action="store_true",
        help="Include jobs that are not yet fully enriched (not confirmed)",
    )
    j.add_argument(
        "--eligibility",
        default="eligible",
        help=(
            "eligible (default confirmed matches) | uncertain | ineligible | all. "
            "Uncertain roles stay in the DB; use --eligibility uncertain to inspect them."
        ),
    )
    j.add_argument("--json", action="store_true")
    j.set_defaults(func=cmd_jobs)

    g = sub.add_parser("digest", help="Print top-N digest")
    g.add_argument("--since", default=None)
    g.add_argument("--json", action="store_true")
    g.add_argument("--save", action="store_true")
    g.set_defaults(func=cmd_digest)

    src = sub.add_parser("sources", help="Company registry + source enablement")
    src.add_argument("--json", action="store_true")
    src.set_defaults(func=cmd_sources)

    sal_cov = sub.add_parser(
        "salary-coverage",
        help="Per-ATS verified / unverified / undisclosed salary coverage",
    )
    sal_cov.add_argument("--json", action="store_true")
    sal_cov.set_defaults(func=cmd_salary_coverage)

    sal_ref = sub.add_parser(
        "salary-refresh",
        help="Backfill missing salaries from descriptions (optional --refetch)",
    )
    sal_ref.add_argument("--limit", type=int, default=500)
    sal_ref.add_argument(
        "--refetch",
        action="store_true",
        help="Also hit Workable/Rippling detail APIs for structured pay (rate-limited)",
    )
    sal_ref.add_argument("--ats", default=None, help="Limit to one ats_provider")
    sal_ref.add_argument("--json", action="store_true")
    sal_ref.set_defaults(func=cmd_salary_refresh)

    doc = sub.add_parser("doctor", help="Environment and source-health diagnostics")
    doc.add_argument("--json", action="store_true")
    doc.set_defaults(func=cmd_doctor)

    e = sub.add_parser("email-digest", help="Email the digest via SMTP or Resend")
    e.add_argument("--since", default=None)
    e.set_defaults(func=cmd_email_digest)

    daily = sub.add_parser("run-daily", help="discover → enrich → rank → digest → optional email")
    daily.add_argument("--limit", type=int, default=40)
    daily.add_argument("--email", action="store_true")
    daily.add_argument("--quiet", action="store_true")
    daily.add_argument("--llm", action="store_true")
    daily.add_argument(
        "--companies",
        action="store_true",
        help="Run company discovery/validation before job discover (off by default)",
    )
    daily.set_defaults(func=cmd_run_daily)

    co = sub.add_parser("companies", help="Company registry discovery and validation")
    co_sub = co.add_subparsers(dest="companies_command", required=True)

    co_d = co_sub.add_parser("discover", help="Discover and validate company boards")
    co_d.add_argument("--no-validate", action="store_true")
    co_d.set_defaults(func=cmd_companies)

    co_v = co_sub.add_parser("validate", help="Re-validate registry boards")
    co_v.add_argument("--ats", default=None)
    co_v.add_argument("--status", default=None)
    co_v.add_argument("--force", action="store_true")
    co_v.set_defaults(func=cmd_companies)

    co_l = co_sub.add_parser("list", help="List companies in SQLite registry")
    co_l.add_argument("--ats", default=None)
    co_l.add_argument("--status", default=None)
    co_l.add_argument("--enabled", choices=["true", "false"], default=None)
    co_l.add_argument("--json", action="store_true")
    co_l.set_defaults(func=cmd_companies)

    co_s = co_sub.add_parser("stats", help="Company registry statistics")
    co_s.set_defaults(func=cmd_companies)

    co_e = co_sub.add_parser("export", help="Export companies in community YAML shape")
    co_e.add_argument("--validated", action="store_true")
    co_e.add_argument("--out", default=None)
    co_e.set_defaults(func=cmd_companies)

    co_i = co_sub.add_parser("import", help="Import community/user company YAML into SQLite")
    co_i.add_argument("path")
    co_i.set_defaults(func=cmd_companies)

    prep = sub.add_parser("prepare", help="Briefing only; no auto draft/submit")
    prep.add_argument("job_id", type=int)
    prep.add_argument(
        "--approve",
        action="store_true",
        help="Acknowledge intent only; still does not draft or submit",
    )
    prep.set_defaults(func=cmd_prepare)

    ia = sub.add_parser("import-alerts", help="Import LinkedIn saved-alert HTML/JSON")
    ia.add_argument("path")
    ia.set_defaults(func=cmd_import_alerts)

    isp = sub.add_parser("import-seen", help="Migrate job_scraper/seen_jobs.json into SQLite")
    isp.add_argument("--path", default=None)
    isp.set_defaults(func=cmd_import_seen)

    mig = sub.add_parser("migrate", help="Import legacy seen_jobs + tracker into SQLite")
    mig.add_argument("--seen", default=None)
    mig.add_argument("--tracker", default=None)
    mig.set_defaults(func=cmd_migrate)

    sa = sub.add_parser("sync-application", help="Record an application into SQLite")
    sa.add_argument("--company", required=True)
    sa.add_argument("--role", required=True)
    sa.add_argument("--status", default="applied")
    sa.add_argument("--notes", default="")
    sa.add_argument("--write-tracker", action="store_true")
    sa.set_defaults(func=cmd_sync_application)

    sc = sub.add_parser(
        "showcase-readme",
        help="Refresh README Top Paying Jobs section from DB (or --from-snapshot)",
    )
    sc.add_argument("--readme", default=None, help="Path to README.md (default: repo root)")
    sc.add_argument(
        "--snapshot",
        default=None,
        help="Path to docs/showcase/top_paying_snapshot.json",
    )
    sc.add_argument("--limit", type=int, default=5)
    sc.add_argument("--max-age-days", type=int, default=14, dest="max_age_days")
    sc.add_argument(
        "--from-snapshot",
        action="store_true",
        dest="from_snapshot",
        help="Render README from existing snapshot only (no DB)",
    )
    sc.add_argument(
        "--allow-empty",
        action="store_true",
        dest="allow_empty",
        help="Overwrite snapshot/README even when selection is empty",
    )
    sc.set_defaults(func=cmd_showcase_readme)

    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        _err(f"error: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001
        _err(f"error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
