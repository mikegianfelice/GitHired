"""API/MCP dataset snapshot — same Canada eligibility as the public shortlist.

Unlike ``site/jobs.json``, this snapshot may include a truncated description
excerpt for ``GET /api/v1/jobs/{id}``. It still never exports profiles, emails,
phones, credentials, or private ranking fingerprints.

Salary fields are **employer-advertised annual base only** — never estimates.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jobseek.public_shortlist.export import (
    DEFAULT_LIMIT,
    DEFAULT_MAX_AGE_DAYS,  # 21-day last_seen window; keep test fixtures relative to now
    DEFAULT_USD_TO_CAD,
    PUBLIC_SEARCH,
    PublicJob,
    _extract_technologies,
    select_public_jobs,
)

API_SCHEMA_VERSION = 1
# Keep Worker bundles under Cloudflare free-tier uncompressed size limits (~1 MiB).
MAX_DESCRIPTION_EXCERPT = 900
# Soft payload safeguard (bytes of compact JSON). Prefer publishing all eligible
# jobs; trim lowest-ranked rows only when the Worker bundle would exceed this.
MAX_SNAPSHOT_BYTES = 950_000
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def strip_html(text: str) -> str:
    plain = _TAG.sub(" ", html.unescape(text or ""))
    return _WS.sub(" ", plain).strip()


def description_excerpt(text: str | None, *, limit: int = MAX_DESCRIPTION_EXCERPT) -> str | None:
    plain = strip_html(text or "")
    if not plain:
        return None
    if len(plain) <= limit:
        return plain
    return plain[: limit - 1].rstrip() + "…"


def _index_raw_jobs(jobs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map public stable id → raw job row for enrichment fields."""
    from jobseek.public_shortlist.export import _stable_id
    from jobseek.filters.apply_url import select_actionable_apply_url

    out: dict[str, dict[str, Any]] = {}
    for job in jobs:
        title = str(job.get("title") or "").strip()
        company = str(job.get("company") or "").strip()
        apply_url, verdict = select_actionable_apply_url(
            primary=job.get("apply_url") or job.get("url"),
            fallbacks=[job.get("url")],
        )
        if not title or not company or not apply_url or not verdict.actionable:
            continue
        clean = apply_url.split("?")[0] if "utm_" in apply_url.casefold() else apply_url
        out[_stable_id(company, title, clean)] = job
    return out


def build_api_job(public: PublicJob, raw: dict[str, Any] | None) -> dict[str, Any]:
    """Merge public card fields with API-only enrichment."""
    raw = raw or {}
    full_plain = strip_html(str(raw.get("description") or ""))
    desc = description_excerpt(str(raw.get("description") or "") or None)
    # Prefer full-description extraction (public shortlist already does this);
    # fall back to public tags, then excerpt-only re-extract.
    tech = list(public.technologies)
    if full_plain:
        tech = _extract_technologies(public.title, public.location, full_plain) or tech
    elif desc:
        tech = _extract_technologies(public.title, public.location, desc) or tech
    total = _parse_total_compensation(str(raw.get("salary_raw") or ""))
    posted = (raw.get("posted_date") or "").strip() or None
    complete = bool(int(raw.get("description_complete") or 0)) if raw else public.verified
    excerpt_truncated = bool(desc and full_plain and desc.rstrip("…").rstrip(".") != full_plain and "…" in (desc or ""))
    if desc and full_plain and len(full_plain) > len(desc.rstrip("…")):
        excerpt_truncated = True
    row = {
        "id": public.id,
        "title": public.title,
        "company": public.company,
        "location": public.location,
        "province": public.province,
        "work_arrangement": public.work_arrangement,
        "remote_scope": public.remote_scope,
        "seniority": public.seniority,
        "track": public.track,
        "salary_min": public.salary_min,
        "salary_max": public.salary_max,
        "salary_currency": public.salary_currency,
        "salary_available": public.salary_available,
        "salary_max_cad": public.salary_max_cad,
        "salary_period": "annual" if public.salary_available else None,
        "salary_kind": "advertised_base" if public.salary_available else "undisclosed",
        "apply_url": public.apply_url,
        "verified": public.verified,
        "first_seen": public.first_seen,
        "last_verified": public.last_verified,
        "discovered_today": public.discovered_today,
        "posted_date": posted,
        "technologies": tech,
        "source": public.source,
        "description_excerpt": desc,
        # True when the underlying stored JD is complete — not that the excerpt is full text.
        "description_complete": complete,
        "description_excerpt_truncated": excerpt_truncated,
    }
    if total:
        row["total_compensation_min"] = total["min"]
        row["total_compensation_max"] = total["max"]
        row["total_compensation_currency"] = total["currency"]
        row["compensation_note"] = (
            "salary_* fields are employer-advertised annual base only; "
            "total_compensation_* is a separate employer-stated total band when present."
        )
    return row


_TOTAL_COMP_IN_RAW = re.compile(
    r"total_comp\s+(?P<cur>CAD|USD)\s+(?P<amin>\d+(?:\.\d+)?)-(?P<amax>\d+(?:\.\d+)?)",
    re.I,
)


def _parse_total_compensation(salary_raw: str) -> dict[str, Any] | None:
    m = _TOTAL_COMP_IN_RAW.search(salary_raw or "")
    if not m:
        return None
    return {
        "min": float(m.group("amin")),
        "max": float(m.group("amax")),
        "currency": m.group("cur").upper(),
    }


def _snapshot_payload(
    api_jobs: list[dict[str, Any]],
    *,
    limit: int,
    generated_at: datetime,
    repo_url: str,
    usd_to_cad: float = DEFAULT_USD_TO_CAD,
    usd_to_cad_date: str | None = None,
    usd_to_cad_source: str | None = None,
) -> dict[str, Any]:
    companies: dict[str, int] = {}
    remote = 0
    with_salary = 0
    for j in api_jobs:
        companies[j["company"]] = companies.get(j["company"], 0) + 1
        if j["work_arrangement"] == "remote":
            remote += 1
        if j["salary_available"]:
            with_salary += 1

    fx = float(usd_to_cad)
    payload: dict[str, Any] = {
        "schema_version": API_SCHEMA_VERSION,
        "dataset_id": hashlib.sha256(
            json.dumps(
                [j["id"] for j in api_jobs],
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()[:16],
        "generated_at": generated_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "githired-api-snapshot",
        "limit": int(limit),
        "count": len(api_jobs),
        "usd_to_cad": fx,
        "repo_url": repo_url,
        "website_url": "https://githired.ca",
        "api_base_url": "https://api.githired.ca",
        "salary_policy": {
            "filter_on": "advertised_annual_base_only",
            "estimates": False,
            "currencies": ["CAD", "USD"],
            "usd_to_cad": fx,
            "note": (
                "Salary filters use employer-advertised annual base pay only. "
                "Missing or non-annual compensation is treated as undisclosed — never inferred."
            ),
        },
        "eligibility": {
            "geography": (
                "Canada-eligible (hard-filter ELIGIBLE) plus optional worldwide-remote "
                "(UNCERTAIN) when include_global_remote is enabled"
            ),
            "ineligible_excluded": True,
            "uncertain_excluded": False,
            "include_global_remote": True,
            "remote_scope": (
                "canada | province | americas | global | local | unspecified — "
                "global requires explicit worldwide/anywhere wording; bare Remote stays out"
            ),
        },
        "stats": {
            "total_jobs": len(api_jobs),
            "total_companies": len(companies),
            "remote_jobs": remote,
            "jobs_with_advertised_salary": with_salary,
        },
        "companies": [
            {"name": name, "active_jobs": count}
            for name, count in sorted(companies.items(), key=lambda kv: (-kv[1], kv[0].casefold()))
        ],
        "disclaimer": (
            "Canada-eligible engineering listings from employer ATS boards. "
            "Not a complete labour-market census. Salaries are advertised annual base only. "
            "Descriptions are truncated excerpts for API detail views."
        ),
        "jobs": api_jobs,
    }
    if usd_to_cad_date:
        payload["usd_to_cad_date"] = str(usd_to_cad_date)
    if usd_to_cad_source:
        payload["usd_to_cad_source"] = str(usd_to_cad_source)
    return payload


def _bytes(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def _strip_field_all(api_jobs: list[dict[str, Any]], field: str) -> None:
    for j in api_jobs:
        j.pop(field, None)


def _fit_payload_with_slimming(
    api_jobs: list[dict[str, Any]],
    *,
    limit: int,
    generated_at: datetime,
    repo_url: str,
    max_bytes: int = MAX_SNAPSHOT_BYTES,
    usd_to_cad: float = DEFAULT_USD_TO_CAD,
    usd_to_cad_date: str | None = None,
    usd_to_cad_source: str | None = None,
) -> dict[str, Any]:
    """Prefer slimming heavy fields before dropping jobs to fit byte budget.

    Order:
      1) Try full payload
      2) Strip description_excerpt from all jobs
      3) Strip technologies from all jobs
      4) Finally drop trailing jobs until within budget
    """
    fx_kwargs = {
        "usd_to_cad": float(usd_to_cad),
        "usd_to_cad_date": usd_to_cad_date,
        "usd_to_cad_source": usd_to_cad_source,
    }
    # Start with a copy to avoid mutating caller
    trimmed = [dict(j) for j in api_jobs]
    payload = _snapshot_payload(
        trimmed, limit=limit, generated_at=generated_at, repo_url=repo_url, **fx_kwargs
    )
    if _bytes(payload) <= max_bytes:
        return payload
    # 2) Strip excerpts (largest per-row blob)
    _strip_field_all(trimmed, "description_excerpt")
    payload = _snapshot_payload(
        trimmed, limit=limit, generated_at=generated_at, repo_url=repo_url, **fx_kwargs
    )
    if _bytes(payload) <= max_bytes:
        return payload
    # 3) Strip technologies (secondary cost; recomputable client-side)
    for j in trimmed:
        j["technologies"] = []
    payload = _snapshot_payload(
        trimmed, limit=limit, generated_at=generated_at, repo_url=repo_url, **fx_kwargs
    )
    if _bytes(payload) <= max_bytes:
        return payload
    # 4) Trim job count (lowest-ranked last)
    while trimmed:
        trimmed.pop()
        payload = _snapshot_payload(
            trimmed, limit=limit, generated_at=generated_at, repo_url=repo_url, **fx_kwargs
        )
        if _bytes(payload) <= max_bytes:
            break
    return payload


def build_api_snapshot(
    raw_jobs: list[dict[str, Any]],
    *,
    limit: int = DEFAULT_LIMIT,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    generated_at: datetime | None = None,
    repo_url: str = "https://github.com/mikegianfelice/GitHired",
    max_bytes: int = MAX_SNAPSHOT_BYTES,
    prior_snapshot_path: Path | None = None,
    usd_to_cad: float = DEFAULT_USD_TO_CAD,
    usd_to_cad_date: str | None = None,
    usd_to_cad_source: str | None = None,
) -> dict[str, Any]:
    """Build the versioned API/MCP dataset from DB-shaped job rows.

    ``usd_to_cad`` defaults to ``DEFAULT_USD_TO_CAD`` (1.35). Export scripts
    resolve a live rate once and pass the same value through selection,
    conversion, payload assembly, and slimming.
    """
    from jobseek.discovery_history import preserve_discovery_timestamps

    generated_at = generated_at or datetime.now(timezone.utc)
    fx = float(usd_to_cad)
    selected = select_public_jobs(
        raw_jobs,
        limit=limit,
        max_age_days=max_age_days,
        now=generated_at,
        search_cfg=PUBLIC_SEARCH,
        require_complete=True,
        usd_to_cad=fx,
    )
    by_id = _index_raw_jobs(raw_jobs)
    api_jobs = [build_api_job(j, by_id.get(j.id)) for j in selected]
    api_jobs = dedupe_api_jobs(api_jobs)
    # Evidence-only CAD/USD twin reconciliation (e.g. Hopper bilingual siblings).
    # Relabel only — does not apply its own FX rate (see sibling_currency.py).
    from jobseek.compensation.sibling_currency import reconcile_sibling_currency

    api_jobs = reconcile_sibling_currency(api_jobs)
    # CI rebuilds use a fresh DB — merge earliest first_seen from the prior
    # committed/R2 snapshot so stable ids keep continuous discovery history.
    preserve_discovery_timestamps(
        api_jobs,
        prior_snapshot_path=prior_snapshot_path,
        today=generated_at.astimezone(timezone.utc).date(),
    )
    return _fit_payload_with_slimming(
        api_jobs,
        limit=limit,
        generated_at=generated_at,
        repo_url=repo_url,
        max_bytes=max_bytes,
        usd_to_cad=fx,
        usd_to_cad_date=usd_to_cad_date,
        usd_to_cad_source=usd_to_cad_source,
    )


def _apply_url_key(job: dict[str, Any]) -> str:
    url = str(job.get("apply_url") or "").strip()
    if not url:
        return ""
    # Normalize by dropping common tracking params
    try:
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
        parts = list(urlsplit(url))
        qs = [(k, v) for k, v in parse_qsl(parts[3], keep_blank_values=True) if not k.lower().startswith("utm_")]
        parts[3] = urlencode(qs)
        clean = urlunsplit(parts)
        return clean.casefold()
    except Exception:
        return url.casefold()


def dedupe_api_jobs(api_jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove duplicate postings by apply_url, preferring with-salary and higher max CAD.

    This is a final safety net after shortlist selection to avoid cross-board duplicates
    where the same employer URL appears more than once.
    """
    best: dict[str, dict[str, Any]] = {}
    for j in api_jobs:
        key = _apply_url_key(j)
        if not key:
            key = f"{j.get('company','').casefold()}|{j.get('title','').casefold()}|{j.get('apply_url','').casefold()}"
        cur = best.get(key)
        if cur is None:
            best[key] = j
            continue
        # Prefer rows with an advertised salary
        cur_with = bool(cur.get("salary_available"))
        new_with = bool(j.get("salary_available"))
        if new_with and not cur_with:
            best[key] = j
            continue
        if new_with == cur_with:
            # Prefer higher salary_max_cad when comparable
            a = float(j.get("salary_max_cad") or 0)
            b = float(cur.get("salary_max_cad") or 0)
            if a > b:
                best[key] = j
                continue
            # Tie-breaker: more recent verification
            if str(j.get("last_verified") or "") > str(cur.get("last_verified") or ""):
                best[key] = j
                continue
    return list(best.values())


def write_api_snapshot(payload: dict[str, Any], path: Path) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    return {
        "ok": True,
        "path": str(path),
        "count": payload.get("count"),
        "dataset_id": payload.get("dataset_id"),
        "generated_at": payload.get("generated_at"),
        "bytes": len(text.encode("utf-8")),
    }
