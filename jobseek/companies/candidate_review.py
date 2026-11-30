"""Review-only company discovery: detect ATS boards and probe Canada tech fit.

Writes evidence to a research YAML for human review. Never enables companies in
``config/companies.yaml`` and never schedules itself in CI workflows.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from jobseek.adapters.detector import Detection, classify_host, detect_careers_page
from jobseek.companies.discover import COMPANY_ADAPTERS
from jobseek.companies.domain_util import canonical_domain
from jobseek.config_loader import load_companies
from jobseek.filters.location import classify_canada_eligibility
from jobseek.filters.tracks import title_matches_selected_tracks
from jobseek.http_client import RateLimitedClient
from jobseek.identity import normalize_text
from jobseek.showcase.top_paying import SHOWCASE_SEARCH

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "registry" / "research" / "company_candidates.yaml"


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_seed_file(path: Path) -> list[dict[str, Any]]:
    """Load candidate employers from a YAML seed file.

    Accepted shapes:
    - ``{candidates: [{name, careers_url, ats?, board_token?}, ...]}``
    - bare list of the same dicts
    - ``{companies: [...]}`` (alias)
    """
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return []
    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, dict):
        rows = raw.get("candidates") or raw.get("companies") or []
    else:
        raise ValueError(f"seed file must be a list or mapping, got {type(raw).__name__}")
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        careers = str(row.get("careers_url") or row.get("url") or "").strip()
        if not name and not careers:
            continue
        out.append(
            {
                "name": name or None,
                "careers_url": careers or None,
                "ats": (str(row["ats"]).strip().lower() if row.get("ats") else None),
                "board_token": (
                    str(row["board_token"]).strip() if row.get("board_token") else None
                ),
                "notes": row.get("notes"),
            }
        )
    return out


def index_configured_companies(
    companies: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Map normalized name → configured company row."""
    rows = companies if companies is not None else load_companies()
    by_name: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        by_name[normalize_text(name)] = row
    return by_name


def _detect(
    careers_url: str,
    client: RateLimitedClient,
    *,
    detect_fn: Callable[..., Detection | None] | None = None,
) -> Detection | None:
    detect_fn = detect_fn or detect_careers_page
    immediate = classify_host(careers_url)
    if immediate and immediate.board_token:
        return immediate
    return detect_fn(careers_url, client)


def _job_as_dict(job: Any) -> dict[str, Any]:
    if hasattr(job, "to_dict"):
        return job.to_dict()
    if isinstance(job, dict):
        return job
    return {
        "title": getattr(job, "title", "") or "",
        "company": getattr(job, "company", "") or "",
        "location_raw": getattr(job, "location_raw", None),
        "description": getattr(job, "description", None) or "",
        "url": getattr(job, "url", "") or "",
    }


def probe_board(
    company: dict[str, Any],
    *,
    client: RateLimitedClient,
    search_cfg: dict[str, Any] | None = None,
    adapters: dict[str, type] | None = None,
    max_sample_titles: int = 8,
) -> dict[str, Any]:
    """Fetch a board and count Canada-eligible track-matched titles."""
    search_cfg = search_cfg or dict(SHOWCASE_SEARCH)
    adapters = adapters or COMPANY_ADAPTERS
    ats = str(company.get("ats") or "").lower()
    evidence: dict[str, Any] = {
        "ats": ats or None,
        "board_token": company.get("board_token"),
        "job_count": 0,
        "canada_eligible": 0,
        "track_matched": 0,
        "canada_track_matched": 0,
        "sample_titles": [],
        "errors": [],
        "http_status": None,
    }
    adapter_cls = adapters.get(ats)
    if adapter_cls is None:
        evidence["errors"].append(f"no adapter for ats={ats!r}")
        evidence["status"] = "unsupported"
        return evidence
    if not company.get("board_token") and ats != "rss":
        evidence["errors"].append("missing board_token")
        evidence["status"] = "invalid"
        return evidence

    adapter = adapter_cls(client)
    try:
        result = adapter.fetch_company(company)
    except Exception as exc:  # noqa: BLE001
        evidence["errors"].append(str(exc))
        evidence["status"] = "transient"
        return evidence

    evidence["http_status"] = result.raw_status
    evidence["errors"].extend(list(result.errors or []))
    jobs = list(result.jobs or [])
    evidence["job_count"] = len(jobs)

    samples: list[str] = []
    ca = 0
    track = 0
    both = 0
    for job in jobs:
        row = _job_as_dict(job)
        title = str(row.get("title") or "")
        on_track = bool(title) and title_matches_selected_tracks(title, search_cfg)
        elig, _verdict, _reasons, _ev = classify_canada_eligibility(row, search_cfg)
        is_ca = elig == "ELIGIBLE"
        if on_track:
            track += 1
        if is_ca:
            ca += 1
        if on_track and is_ca:
            both += 1
            if len(samples) < max_sample_titles:
                samples.append(title)
        elif on_track and len(samples) < max_sample_titles and not samples:
            samples.append(title)

    evidence["canada_eligible"] = ca
    evidence["track_matched"] = track
    evidence["canada_track_matched"] = both
    evidence["sample_titles"] = samples
    if result.raw_status == 404:
        evidence["status"] = "invalid"
    elif result.raw_status in (429, 500, 502, 503, 504) or result.raw_status is None:
        evidence["status"] = "transient"
    elif result.raw_status != 200:
        evidence["status"] = "invalid"
    elif not jobs:
        evidence["status"] = "empty"
    else:
        evidence["status"] = "ok"
    return evidence


def review_candidate(
    seed: dict[str, Any],
    *,
    client: RateLimitedClient,
    configured: dict[str, dict[str, Any]] | None = None,
    search_cfg: dict[str, Any] | None = None,
    adapters: dict[str, type] | None = None,
    probe: bool = True,
    detect_fn: Callable[..., Detection | None] | None = None,
) -> dict[str, Any]:
    """Detect ATS + optionally probe one seed employer. Never mutates companies.yaml."""
    configured = configured if configured is not None else index_configured_companies()
    name = str(seed.get("name") or "").strip()
    careers = str(seed.get("careers_url") or "").strip()
    ats = (seed.get("ats") or None)
    token = seed.get("board_token") or None
    detection_evidence: dict[str, Any] = {}

    if careers and (not ats or not token):
        try:
            detection = _detect(careers, client, detect_fn=detect_fn)
        except Exception as exc:  # noqa: BLE001
            detection = None
            detection_evidence["detect_error"] = str(exc)
        if detection:
            detection_evidence = {
                "confidence": detection.confidence,
                "evidence_url": detection.evidence_url,
                "detected_ats": detection.ats,
                "detected_board_token": detection.board_token,
            }
            ats = ats or detection.ats
            token = token or detection.board_token

    if not name:
        name = token or canonical_domain(careers) or "unknown"

    existing = configured.get(normalize_text(name))
    already = existing is not None
    if already and existing:
        # Prefer configured board when names collide so review stays honest.
        ats = ats or existing.get("ats")
        token = token or existing.get("board_token") or existing.get("site_slug")
        careers = careers or str(existing.get("careers_url") or "")

    company = {
        "name": name,
        "careers_url": careers or None,
        "ats": (str(ats).lower() if ats else "unknown"),
        "board_token": token,
        "domain": canonical_domain(careers) if careers else None,
    }

    probe_evidence: dict[str, Any] = {}
    if probe and company["ats"] != "unknown" and (
        company.get("board_token") or company["ats"] == "rss"
    ):
        probe_evidence = probe_board(
            company,
            client=client,
            search_cfg=search_cfg,
            adapters=adapters,
        )
    elif probe:
        probe_evidence = {
            "status": "skipped",
            "errors": ["insufficient ats/board_token to probe"],
            "job_count": 0,
            "canada_eligible": 0,
            "track_matched": 0,
            "canada_track_matched": 0,
            "sample_titles": [],
        }

    ca_track = int(probe_evidence.get("canada_track_matched") or 0)
    status = str(probe_evidence.get("status") or ("detected" if token else "undetected"))
    recommend = (
        (not already)
        and status == "ok"
        and ca_track > 0
        and company["ats"] in (adapters or COMPANY_ADAPTERS)
    )

    return {
        "name": name,
        "careers_url": company.get("careers_url"),
        "ats": company.get("ats"),
        "board_token": company.get("board_token"),
        "domain": company.get("domain"),
        "already_in_config": already,
        "configured_enabled": bool(existing.get("enabled", True)) if existing else None,
        "recommend_enable": recommend,
        "status": status,
        "canada_track_matched": ca_track,
        "job_count": int(probe_evidence.get("job_count") or 0),
        "evidence": {
            "detection": detection_evidence,
            "probe": probe_evidence,
            "seed_notes": seed.get("notes"),
            "reviewed_at": _utcnow_iso(),
        },
        # Explicit: review output only — never written to config/companies.yaml.
        "auto_enable": False,
    }


def write_review_document(
    path: Path,
    candidates: list[dict[str, Any]],
    *,
    meta: dict[str, Any] | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "researched_at": _utcnow_iso(),
        "note": (
            "Human review only. Do not auto-enable these employers in "
            "config/companies.yaml. Copy approved rows manually after verification."
        ),
        "meta": meta or {},
        "candidates": candidates,
    }
    path.write_text(
        yaml.safe_dump(doc, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return path


def run_candidate_review(
    seeds: list[dict[str, Any]],
    *,
    out_path: Path = DEFAULT_OUT,
    probe: bool = True,
    limit: int | None = None,
    client: RateLimitedClient | None = None,
    search_cfg: dict[str, Any] | None = None,
    adapters: dict[str, type] | None = None,
    configured: dict[str, dict[str, Any]] | None = None,
    detect_fn: Callable[..., Detection | None] | None = None,
) -> dict[str, Any]:
    """Review seed employers and write ``company_candidates.yaml``. Never mutates config."""
    owned = client is None
    client = client or RateLimitedClient()
    configured = configured if configured is not None else index_configured_companies()
    work = list(seeds)
    if limit is not None:
        work = work[: max(0, int(limit))]

    results: list[dict[str, Any]] = []
    try:
        for seed in work:
            results.append(
                review_candidate(
                    seed,
                    client=client,
                    configured=configured,
                    search_cfg=search_cfg,
                    adapters=adapters,
                    probe=probe,
                    detect_fn=detect_fn,
                )
            )
    finally:
        if owned:
            client.close()

    write_review_document(
        out_path,
        results,
        meta={
            "seed_count": len(seeds),
            "reviewed": len(results),
            "recommend_enable": sum(1 for r in results if r.get("recommend_enable")),
            "already_in_config": sum(1 for r in results if r.get("already_in_config")),
            "probe": probe,
        },
    )
    return {
        "ok": True,
        "out": str(out_path),
        "reviewed": len(results),
        "recommend_enable": sum(1 for r in results if r.get("recommend_enable")),
        "candidates": results,
    }
