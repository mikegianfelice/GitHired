"""Workday public CXS guest-board adapter.

Uses unauthenticated ``/wday/cxs/{tenant}/{site}/jobs`` list endpoints with
offset pagination, then hydrates each posting via
``/wday/cxs/{tenant}/{site}/job/{id}``. Keyword ``searchText`` is intentionally
unused — Phase 4 found it unreliable without a browser session.

Company config (verified boards only; never invent endpoints)::

    ats: workday
    board_token: "intactfc.wd3.myworkdayjobs.com/intactfc/intactfc"  # host/tenant/site
    # or explicit fields:
    workday_host: intactfc.wd3.myworkdayjobs.com
    workday_tenant: intactfc
    board_token: intactfc   # site id
"""

from __future__ import annotations

import logging
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from jobseek.adapters.base import AdapterResult
from jobseek.http_client import HttpResponse, RateLimitedClient
from jobseek.models import RawJob

_PAGE_SIZE = 20
_DEFAULT_DETAIL_CONCURRENCY = 4
# After the first list page (which reveals ``total``), fetch remaining offsets
# with bounded concurrency. Workday CXS hard-caps limit at 20; large boards
# (RBC ~40 pages) are otherwise dominated by ~5s/page RTT. Deduplicate by
# externalPath and mark incomplete when coverage is clearly short.
# Default 2 (was 3) to cut parallel CXS burst pressure that triggers 429s.
_DEFAULT_LIST_PAGE_CONCURRENCY = 2
_DEFAULT_LIST_BUDGET_S = 180.0
_DEFAULT_DETAIL_BUDGET_S = 120.0
# Large Canadian bank/insurer tenants raise the per-board list budget to this
# when the configured budget is lower (or unset). Kept deliberately short so a
# Cloudflare-challenged pagination walk cannot burn most of a 90-minute job.
# Applied on every fetch_company pass (including discover's later-retry).
_LARGE_TENANT_LIST_BUDGET_S = 180.0
_LARGE_LIST_TENANTS = frozenset(
    {"rbc", "td", "bmo", "manulife", "sunlife", "cibc"}
)
# Legacy alias: company_budget_s maps to detail budget when list budget unset.
_DEFAULT_COMPANY_BUDGET_S = _DEFAULT_DETAIL_BUDGET_S
_DEFAULT_DESCRIPTION_TTL_S = 7 * 24 * 3600  # 7 days
# Bounded adapter-level retries for list pages and detail fetches.
_HTTP_RETRY_ATTEMPTS = 4
_HTTP_RETRY_BASE_S = 1.0
# Cap for 5xx / network exponential backoff (not Retry-After, not bare 429).
_HTTP_RETRY_CAP_S = 20.0
# Honor Retry-After headers up to this (e.g. 45s must actually wait).
_HTTP_RETRY_AFTER_CAP_S = 90.0
# Bare 429 (no Retry-After): long spacing between attempts of the same page.
_HTTP_429_BACKOFF_S = (15.0, 30.0, 60.0)
# Leave this much list/detail budget so one more request can still run.
_RETRY_BUDGET_RESERVE_S = 2.0
_PARALLEL_PAGE_PACE_S = (0.12, 0.35)
# Serial / hot-tenant spacing between list pages (and before page 0).
_SERIAL_PAGE_PACE_S = (1.5, 3.0)
_HOT_PAGE_PACE_S = (2.0, 4.0)
_HOT_CLIENT_INTERVAL_S = 0.75
_THROTTLED_CLIENT_INTERVAL_S = 1.25
# Boards that 429 under parallel CXS bursts even at modest size — start serial
# with slower pacing rather than discovering the limit mid-board.
_HOT_LIST_TENANTS = frozenset(
    {
        "intactfc",
        "arcticwolf",
        "canadiantirecorporation",
        "lifeworks",
        "interac",
        "bb",  # BlackBerry
        "desjardins",
        "litera",
    }
)
# Hot boards whose empty searchText page-0 is mostly non-tech (Intact: R156363
# only under developer/AI Developer). Reuse the large-tenant developer+engineer
# pair — do not invent new search strings.
_EMPTY_SEARCH_TECH_QUERY_TENANTS = frozenset({"intactfc"})
_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
_LOCATION_COUNT = re.compile(r"^\s*\d+\s+locations?\s*$", re.I)
_POSTED_AGO = re.compile(r"Posted\s+(\d+)\s+Days?\s+Ago", re.I)
# Chrome 131 Win10 desktop UA — Cloudflare managed challenges reject the older
# Linux Chrome/119 shape that RateLimitedClient / workday_http_client default to.
_WORKDAY_CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
log = logging.getLogger("jobseek.workday")

# Process-wide serialization against the shared myworkdayjobs CDN.
# Workflows may still set workday_company_concurrency: 2|3; these gates make
# concurrent pool workers queue so at most one company list (and ideally one
# HTTP call) runs at a time. Non-Workday ATS pools are unaffected.
_WORKDAY_COMPANY_LIST_GATE = threading.Lock()
_WORKDAY_HTTP_GATE = threading.RLock()
_workday_company_list_inflight = 0
_workday_company_list_inflight_lock = threading.Lock()
_workday_http_inflight = 0
_workday_http_inflight_lock = threading.Lock()


def workday_company_list_inflight() -> int:
    """Return how many Workday company lists currently hold the process gate."""
    with _workday_company_list_inflight_lock:
        return _workday_company_list_inflight


def workday_http_inflight() -> int:
    """Return how many Workday HTTP calls currently hold the process HTTP gate."""
    with _workday_http_inflight_lock:
        return _workday_http_inflight


@contextmanager
def _company_list_gate() -> Iterator[None]:
    global _workday_company_list_inflight
    with _WORKDAY_COMPANY_LIST_GATE:
        with _workday_company_list_inflight_lock:
            _workday_company_list_inflight += 1
            current = _workday_company_list_inflight
        if current > 1:
            log.error(
                "workday company list gate invariant broken: inflight=%s", current
            )
        try:
            yield
        finally:
            with _workday_company_list_inflight_lock:
                _workday_company_list_inflight = max(
                    0, _workday_company_list_inflight - 1
                )


@contextmanager
def _http_gate() -> Iterator[None]:
    global _workday_http_inflight
    with _WORKDAY_HTTP_GATE:
        with _workday_http_inflight_lock:
            _workday_http_inflight += 1
            current = _workday_http_inflight
        if current > 1:
            log.error("workday HTTP gate invariant broken: inflight=%s", current)
        try:
            yield
        finally:
            with _workday_http_inflight_lock:
                _workday_http_inflight = max(0, _workday_http_inflight - 1)


def _env_list_page_concurrency(default: int = _DEFAULT_LIST_PAGE_CONCURRENCY) -> int:
    """Read WORKDAY_LIST_PAGE_CONCURRENCY when set; otherwise use safe default."""
    raw = (os.environ.get("WORKDAY_LIST_PAGE_CONCURRENCY") or "").strip()
    if not raw:
        return default
    try:
        return max(1, min(int(raw), 4))
    except ValueError:
        return default


def _parse_retry_after_s(value: str | None) -> float | None:
    """Parse Retry-After as delta-seconds (digits) or HTTP-date; None if unusable."""
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    if text.isdigit():
        return float(text)
    try:
        # HTTP-date → absolute; convert to delay from now.
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(text)
        delay = when.timestamp() - time.time()
        return delay if delay > 0 else 0.0
    except Exception:  # noqa: BLE001
        return None


def _retry_delay_s(
    attempt: int,
    retry_after: str | None = None,
    *,
    status: int | None = None,
) -> float:
    """Backoff for Workday HTTP retries (``attempt`` is 0-based).

    Prefer ``Retry-After`` when present (capped at ``_HTTP_RETRY_AFTER_CAP_S`` so
    a 45s header is actually waited). Bare 429 uses a long schedule
    (15s → 30s → 60s + light jitter). Other retryable failures keep short
    exponential backoff capped at ``_HTTP_RETRY_CAP_S``.
    """
    ra = _parse_retry_after_s(retry_after)
    if ra is not None:
        return min(max(0.0, ra), _HTTP_RETRY_AFTER_CAP_S)
    if status == 429:
        idx = min(max(0, int(attempt)), len(_HTTP_429_BACKOFF_S) - 1)
        base = float(_HTTP_429_BACKOFF_S[idx])
        jitter = random.uniform(0.0, min(3.0, base * 0.1))
        return base + jitter
    base = _HTTP_RETRY_BASE_S * (2**attempt)
    jitter = random.uniform(0.0, min(1.0, base * 0.25))
    return min(base + jitter, _HTTP_RETRY_CAP_S)


def _clamp_retry_sleep_s(
    delay: float,
    *,
    deadline_monotonic: float | None,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> float:
    """Clamp sleep to remaining budget, reserving time for one more request."""
    if delay <= 0:
        return 0.0
    if deadline_monotonic is None:
        return float(delay)
    remaining = float(deadline_monotonic) - float(monotonic_fn()) - _RETRY_BUDGET_RESERVE_S
    if remaining <= 0:
        return 0.0
    return min(float(delay), remaining)


def _is_retryable_status(status: int) -> bool:
    return status in _RETRYABLE_STATUS


def _response_header(resp: HttpResponse, name: str) -> str | None:
    """Case-insensitive header lookup across HttpResponse shapes."""
    if hasattr(resp, "header"):
        try:
            value = resp.header(name)
        except Exception:  # noqa: BLE001
            value = None
        if value is not None:
            return value
    headers = getattr(resp, "headers", None) or {}
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return value
    return None


def _cxs_browser_headers(
    host: str,
    site: str,
    *,
    method: str = "GET",
    path_id: str | None = None,
) -> dict[str, str]:
    """Browser-like headers for Workday CXS list POST / detail GET.

    Shared by list and detail so Cloudflare managed challenges see a coherent
    Chrome desktop careers-site Origin/Referer pair (not the bare JSON client).
    """
    host_clean = (
        (host or "")
        .strip()
        .removeprefix("https://")
        .removeprefix("http://")
        .rstrip("/")
    )
    site_clean = (site or "").strip().strip("/")
    origin = f"https://{host_clean}"
    if path_id:
        referer = f"{origin}/{site_clean}/job/{path_id.lstrip('/')}"
    else:
        referer = f"{origin}/{site_clean}"
    headers = {
        "User-Agent": _WORKDAY_CHROME_UA,
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": origin,
        "Referer": referer,
    }
    if method.upper() == "POST":
        headers["Content-Type"] = "application/json"
    return headers


def _http_with_retry(
    label: str,
    do_request: Callable[[], HttpResponse],
    *,
    max_attempts: int = _HTTP_RETRY_ATTEMPTS,
    sleep_fn: Callable[[float], None] = time.sleep,
    on_retryable: Callable[[int], None] | None = None,
    deadline_monotonic: float | None = None,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> HttpResponse:
    """Run ``do_request`` with bounded retries on 429/5xx.

    Network/transport failures raised by the client are retried the same way.
    After exhaustion, the last HTTP response is returned (or the last error
    re-raised when no response was obtained).

    ``on_retryable`` (if set) is invoked with the HTTP status each time a
    retryable response is observed — including the final exhausted attempt —
    so callers can adapt pacing without waiting for a hard failure.

    ``deadline_monotonic`` (optional) clamps sleeps so retries never consume
    the entire list/detail budget; a zero clamp stops further retries.
    """
    attempts = max(1, int(max_attempts))
    last_exc: Exception | None = None
    last_resp: HttpResponse | None = None
    for attempt in range(attempts):
        try:
            resp = do_request()
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt >= attempts - 1:
                raise
            delay = _clamp_retry_sleep_s(
                _retry_delay_s(attempt),
                deadline_monotonic=deadline_monotonic,
                monotonic_fn=monotonic_fn,
            )
            if delay <= 0:
                raise
            log.warning(
                "workday %s network error attempt=%s/%s sleep_s=%.2f err=%s",
                label,
                attempt + 1,
                attempts,
                delay,
                exc,
            )
            sleep_fn(delay)
            continue
        last_resp = resp
        if _is_retryable_status(resp.status_code):
            if on_retryable is not None:
                try:
                    on_retryable(resp.status_code)
                except Exception:  # noqa: BLE001
                    pass
            if attempt >= attempts - 1:
                return resp
            retry_after = _response_header(resp, "Retry-After")
            delay = _clamp_retry_sleep_s(
                _retry_delay_s(attempt, retry_after, status=resp.status_code),
                deadline_monotonic=deadline_monotonic,
                monotonic_fn=monotonic_fn,
            )
            # Cloudflare managed challenges surface as 429 with cf-mitigated.
            cf_mitigated = (
                _response_header(resp, "cf-mitigated")
                if resp.status_code == 429
                else None
            )
            log.warning(
                "workday %s HTTP %s attempt=%s/%s sleep_s=%.2f "
                "retry_after=%s cf_mitigated=%s",
                label,
                resp.status_code,
                attempt + 1,
                attempts,
                delay,
                retry_after,
                cf_mitigated,
            )
            if delay <= 0:
                return resp
            sleep_fn(delay)
            continue
        return resp
    if last_resp is not None:
        return last_resp
    raise RuntimeError(f"workday {label} failed with no response: {last_exc}")


def _parse_ts(value: str | None) -> float | None:
    if not value:
        return None
    try:
        from datetime import datetime, timezone

        raw = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def description_cache_fresh(
    entry: dict[str, Any] | None,
    *,
    ttl_s: float,
    now: float | None = None,
) -> bool:
    """True when cached description is complete and within TTL."""
    if not entry or not entry.get("description_complete"):
        return False
    desc = entry.get("description") or ""
    if not str(desc).strip():
        return False
    fetched = _parse_ts(entry.get("description_fetched_at"))
    if fetched is None:
        return False
    clock = now if now is not None else time.time()
    return (clock - fetched) <= ttl_s


def list_location_needs_detail(locations_text: str | None) -> bool:
    """True when list-level location is missing or a multi-location stub."""
    text = (locations_text or "").strip()
    if not text:
        return True
    return bool(_LOCATION_COUNT.match(text))


def cached_location_usable(entry: dict[str, Any] | None) -> bool:
    """True when cache has a resolved location (not a multi-location stub)."""
    if not entry:
        return False
    loc = str(entry.get("location_raw") or "").strip()
    return bool(loc) and not list_location_needs_detail(loc)


def lookup_description_cache(
    cache: dict[str, dict[str, Any]],
    *,
    listing: dict[str, Any],
    path_id: str | None,
) -> dict[str, Any] | None:
    """Resolve a cache entry by req id and/or path id (multi-key index)."""
    keys: list[str] = []
    req = _job_req_id({}, listing)
    if req:
        keys.append(str(req))
    if path_id:
        keys.append(str(path_id))
    for key in keys:
        hit = cache.get(key)
        if hit:
            return hit
    return None


def list_location_contradicts_cache(
    listing: dict[str, Any],
    cached: dict[str, Any] | None,
) -> bool:
    """True when a specific list location clearly differs from cached resolved geo."""
    if not cached:
        return False
    list_loc = str(listing.get("locationsText") or "").strip()
    cached_loc = str(cached.get("location_raw") or "").strip()
    if not list_loc or not cached_loc:
        return False
    if list_location_needs_detail(list_loc):
        return False
    left = list_loc.casefold()
    right = cached_loc.casefold()
    return left not in right and right not in left


def detail_required_for_listing(listing: dict[str, Any]) -> bool:
    """Whether CXS detail hydration is required for location/description completeness.

    List payloads never include job descriptions. Multi-location stubs ("5 Locations")
    also lack usable geography. Always hydrate in those cases. When list location is
    already specific we still hydrate for description (ranking/geo evidence) — callers
    that only need URLs can pass ``fetch_details=False``.
    """
    # Description is never on the list endpoint — detail is required for completeness.
    _ = listing
    return True


def parse_workday_board(company: dict[str, Any]) -> tuple[str, str, str] | None:
    """Return ``(host, tenant, site)`` from company config, or None if incomplete."""
    host = (company.get("workday_host") or "").strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
    tenant = (company.get("workday_tenant") or "").strip()
    site = (company.get("workday_site") or company.get("board_token") or company.get("site_slug") or "").strip()

    if host and tenant and site and "/" not in site and "myworkdayjobs.com" in host:
        return host, tenant, site

    token = (company.get("board_token") or company.get("site_slug") or "").strip().removeprefix("https://").removeprefix("http://")
    if not token:
        return None
    parts = [p for p in token.split("/") if p]
    if len(parts) == 3 and "myworkdayjobs.com" in parts[0].lower():
        return parts[0].lower(), parts[1], parts[2]
    if len(parts) == 2 and host and "myworkdayjobs.com" in host:
        # tenant/site with separate host
        return host, parts[0], parts[1]
    return None


def workday_apply_url(host: str, site: str, external_path: str) -> str | None:
    """Build the official guest apply URL from a verified list ``externalPath``."""
    path = (external_path or "").strip()
    # Only accept canonical Workday externalPath values that start with '/job/'.
    # Some payloads may omit the leading slash — normalize first, then validate.
    if not path.startswith("/"):
        path = "/" + path
    if not path.startswith("/job/"):
        return None
    host = host.strip().lower().removeprefix("https://").removeprefix("http://")
    site = site.strip().strip("/")
    if not host or not site or "myworkdayjobs.com" not in host:
        return None
    # externalPath already URL-encoded by Workday; do not re-quote path segments blindly
    return f"https://{host}/{site}{path}"


def _cxs_jobs_url(host: str, tenant: str, site: str) -> str:
    return f"https://{host}/wday/cxs/{tenant}/{site}/jobs"


def _cxs_job_url(host: str, tenant: str, site: str, job_path_id: str) -> str:
    # job_path_id is the final path segment of externalPath (already encoded)
    return f"https://{host}/wday/cxs/{tenant}/{site}/job/{job_path_id}"


def _job_path_id(external_path: str) -> str | None:
    path = (external_path or "").strip().rstrip("/")
    if not path:
        return None
    return path.split("/")[-1] or None


def _combine_locations(
    primary: str | None,
    additional: list[str] | None,
    remote_type: str | None,
    list_locations_text: str | None = None,
) -> str | None:
    parts: list[str] = []
    if primary and str(primary).strip():
        parts.append(str(primary).strip())
    for loc in additional or []:
        text = str(loc).strip()
        if text and text not in parts:
            parts.append(text)
    # List endpoint sometimes only says "N Locations" — keep as weak signal if no detail
    if not parts and list_locations_text and not _LOCATION_COUNT.match(list_locations_text):
        parts.append(list_locations_text.strip())
    elif not parts and list_locations_text:
        parts.append(list_locations_text.strip())
    if remote_type and str(remote_type).strip():
        rt = str(remote_type).strip()
        if rt.casefold() not in " ".join(parts).casefold():
            parts.append(rt)
    return "; ".join(parts) if parts else None


def _posted_date(info: dict[str, Any], list_posted: str | None) -> str | None:
    for key in ("startDate", "posted", "postedOn"):
        val = info.get(key)
        if isinstance(val, str) and re.match(r"^\d{4}-\d{2}-\d{2}", val):
            return val[:10]
    # list postedOn is relative ("Posted 22 Days Ago") — leave unset
    if list_posted and re.match(r"^\d{4}-\d{2}-\d{2}", list_posted):
        return list_posted[:10]
    return None


def _job_req_id(info: dict[str, Any], listing: dict[str, Any]) -> str | None:
    for key in ("jobReqId", "jobPostingId", "id"):
        val = info.get(key)
        if val:
            return str(val).strip()
    bullets = listing.get("bulletFields")
    if isinstance(bullets, list) and bullets:
        return str(bullets[0]).strip() or None
    return _job_path_id(str(listing.get("externalPath") or ""))


def normalize_workday_job(
    *,
    company_name: str,
    host: str,
    site: str,
    listing: dict[str, Any],
    detail: dict[str, Any] | None,
) -> RawJob | None:
    """Normalize list (+ optional detail) payloads into a RawJob.

    Returns None when an official apply URL cannot be constructed/verified.
    """
    title = (listing.get("title") or "").strip()
    external_path = (listing.get("externalPath") or "").strip()
    if not title or not external_path:
        return None

    info = (detail or {}).get("jobPostingInfo") if isinstance(detail, dict) else None
    if not isinstance(info, dict):
        info = {}

    apply_url = (info.get("externalUrl") or "").strip() or None
    constructed = workday_apply_url(host, site, external_path)
    if apply_url and "myworkdayjobs.com" not in apply_url.casefold():
        # Unexpected host — prefer constructed official guest URL when available
        apply_url = constructed
    if not apply_url:
        apply_url = constructed
    if not apply_url:
        return None

    if info.get("title"):
        title = str(info["title"]).strip() or title

    location_raw = _combine_locations(
        info.get("location"),
        info.get("additionalLocations") if isinstance(info.get("additionalLocations"), list) else None,
        info.get("remoteType"),
        list_locations_text=listing.get("locationsText"),
    )
    description = info.get("jobDescription")
    if isinstance(description, str):
        description = description.strip() or None
    else:
        description = None

    job_id = _job_req_id(info, listing)
    posted = _posted_date(info, listing.get("postedOn") if isinstance(listing.get("postedOn"), str) else None)

    payload = {"listing": listing, "detail": detail} if detail is not None else {"listing": listing}

    complete = bool(description)
    from datetime import datetime, timezone

    fetched_at = (
        datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if complete else None
    )

    # Salary: prefer rare structured CXS fields; else parse explicit description text.
    # List-only discovery typically has no description — extraction runs when enrich hydrates.
    from jobseek.filters.salary import (
        apply_salary_info_to_raw,
        currency_hint_from_location,
        extract_salary_from_text,
        from_structured,
        strip_html,
    )

    salary_raw = smin = smax = scur = None
    structured_min = info.get("salaryMin") or info.get("minimumSalary") or info.get("payMin")
    structured_max = info.get("salaryMax") or info.get("maximumSalary") or info.get("payMax")
    structured_cur = info.get("currency") or info.get("salaryCurrency") or info.get("payCurrency")
    pay_hint = currency_hint_from_location(location_raw)
    if structured_min is not None or structured_max is not None:
        try:
            info_sal = from_structured(
                amin=float(structured_min) if structured_min is not None else None,
                amax=float(structured_max) if structured_max is not None else None,
                currency=str(structured_cur) if structured_cur else pay_hint,
                interval="year",
                raw=None,
                source="structured_ats",
            )
            salary_raw, smin, smax, scur = apply_salary_info_to_raw(info=info_sal)
        except (TypeError, ValueError):
            pass
    if smin is None and description:
        info_sal = extract_salary_from_text(
            strip_html(description),
            currency_hint=pay_hint,
            location_hint=location_raw,
        )
        salary_raw, smin, smax, scur = apply_salary_info_to_raw(info=info_sal)

    return RawJob(
        company=company_name,
        title=title,
        url=apply_url,
        apply_url=apply_url,
        source="workday",
        ats_provider="workday",
        ats_job_id=job_id,
        location_raw=location_raw,
        description=description,
        salary_raw=salary_raw,
        salary_min=smin,
        salary_max=smax,
        salary_currency=scur,
        posted_date=posted,
        raw_payload=payload,
        description_complete=complete,
        description_fetched_at=fetched_at,
    )


class WorkdayAdapter:
    name = "workday"

    def __init__(
        self,
        client: RateLimitedClient | None = None,
        *,
        page_size: int = _PAGE_SIZE,
        fetch_details: bool = True,
        max_jobs: int | None = None,
        detail_concurrency: int = _DEFAULT_DETAIL_CONCURRENCY,
        list_page_concurrency: int | None = None,
        company_budget_s: float | None = _DEFAULT_COMPANY_BUDGET_S,
        list_budget_s: float | None = _DEFAULT_LIST_BUDGET_S,
        detail_budget_s: float | None = None,
        description_ttl_s: float = _DEFAULT_DESCRIPTION_TTL_S,
        force_refresh: bool = False,
        complete: bool = False,
        description_cache: dict[str, dict[str, Any]] | None = None,
        search_text: str | None = None,
    ) -> None:
        # Shared keep-alive client; slightly tighter spacing is safe with the
        # global throttle lock and bounded detail concurrency below.
        self.client = client or RateLimitedClient(min_interval_s=0.25)
        self.page_size = max(1, min(page_size, 20))  # Workday CXS hard-caps at 20
        self.fetch_details = fetch_details
        self.max_jobs = max_jobs
        self.detail_concurrency = max(1, min(int(detail_concurrency), 8))
        raw_list_conc = (
            _env_list_page_concurrency()
            if list_page_concurrency is None
            else int(list_page_concurrency)
        )
        self.list_page_concurrency = max(1, min(raw_list_conc, 4))
        self.description_ttl_s = float(description_ttl_s)
        # Injected in tests to assert backoff without wall-clock sleeps.
        self._sleep_fn: Callable[[float], None] = time.sleep
        self._monotonic_fn: Callable[[], float] = time.monotonic
        # Set for the duration of a company fetch so retries clamp to budgets.
        self._list_deadline_monotonic: float | None = None
        self._detail_deadline_monotonic: float | None = None
        self.force_refresh = bool(force_refresh)
        self._description_cache = dict(description_cache or {})
        # Optional query hint to reduce page counts on large tenants (e.g., banks)
        self.search_text = (search_text or "").strip()
        # List pacing: parallel boards use a short jitter; hot/serial boards and
        # post-429 adaptive throttle widen this range.
        self._list_page_pace_s: tuple[float, float] = _PARALLEL_PAGE_PACE_S
        self._list_throttle_level: int = 0
        # complete=True disables wall clocks (full list + hydration).
        if complete:
            self.list_budget_s: float | None = None
            self.detail_budget_s: float | None = None
            self.company_budget_s = None
        else:
            self.list_budget_s = (
                None
                if list_budget_s is None or float(list_budget_s) <= 0
                else float(list_budget_s)
            )
            # Prefer explicit detail_budget_s; fall back to legacy company_budget_s.
            raw_detail = (
                detail_budget_s if detail_budget_s is not None else company_budget_s
            )
            if raw_detail is None or float(raw_detail) <= 0:
                self.detail_budget_s = None
            else:
                self.detail_budget_s = float(raw_detail)
            self.company_budget_s = self.detail_budget_s

    def set_description_cache(self, cache: dict[str, dict[str, Any]] | None) -> None:
        """Deprecated for concurrent use — prefer ``fetch_company(..., description_cache=)``."""
        self._description_cache = dict(cache or {})

    def _set_client_min_interval(self, floor_s: float) -> None:
        """Raise the HTTP client's per-request floor when supported."""
        current = float(getattr(self.client, "min_interval_s", 0.0) or 0.0)
        if hasattr(self.client, "min_interval_s"):
            self.client.min_interval_s = max(current, float(floor_s))

    def _apply_serial_list_pacing(self, *, hot: bool = False) -> None:
        """Force serial list pagination with polite spacing (hot boards start here)."""
        self.list_page_concurrency = 1
        self._list_page_pace_s = _HOT_PAGE_PACE_S if hot else _SERIAL_PAGE_PACE_S
        self._set_client_min_interval(
            _HOT_CLIENT_INTERVAL_S if hot else max(_HOT_CLIENT_INTERVAL_S * 0.75, 0.5)
        )

    def _on_list_rate_limit(self, *, status: int | None = None) -> None:
        """Drop concurrency and slow pacing after a 429 (or similar) on list pages."""
        self._list_throttle_level = min(5, int(self._list_throttle_level) + 1)
        self.list_page_concurrency = 1
        level = self._list_throttle_level
        lo = min(8.0, _HOT_PAGE_PACE_S[0] * level)
        hi = min(12.0, _HOT_PAGE_PACE_S[1] * level)
        self._list_page_pace_s = (lo, hi)
        self._set_client_min_interval(_THROTTLED_CLIENT_INTERVAL_S * max(1.0, level * 0.5))
        log.info(
            "workday list throttle escalate level=%s concurrency=1 pace=(%.2f,%.2f) "
            "client_interval_s=%s status=%s",
            level,
            lo,
            hi,
            getattr(self.client, "min_interval_s", None),
            status,
        )

    def _pace_list_page(self) -> None:
        lo, hi = self._list_page_pace_s
        if hi <= 0:
            return
        self._sleep_fn(random.uniform(max(0.0, lo), max(lo, hi)))

    def clone(
        self,
        *,
        client: RateLimitedClient | None = None,
        description_cache: dict[str, dict[str, Any]] | None = None,
    ) -> "WorkdayAdapter":
        """Return an isolated adapter sharing config; optional private client/cache."""
        cloned = WorkdayAdapter(
            client or self.client,
            page_size=self.page_size,
            fetch_details=self.fetch_details,
            max_jobs=self.max_jobs,
            detail_concurrency=self.detail_concurrency,
            list_page_concurrency=self.list_page_concurrency,
            company_budget_s=self.company_budget_s,
            list_budget_s=self.list_budget_s,
            detail_budget_s=self.detail_budget_s,
            description_ttl_s=self.description_ttl_s,
            force_refresh=self.force_refresh,
            complete=self.list_budget_s is None and self.detail_budget_s is None,
            description_cache=description_cache,
        )
        cloned._list_page_pace_s = self._list_page_pace_s
        cloned._list_throttle_level = self._list_throttle_level
        return cloned

    def fetch_company(
        self,
        company: dict,
        *,
        description_cache: dict[str, dict[str, Any]] | None = None,
    ) -> AdapterResult:
        """Fetch one company board.

        ``description_cache`` is request-scoped and never written back to shared
        adapter state — safe under concurrent company workers.
        """
        # Request-local cache: do not mutate self._description_cache (shared-instance bug).
        local_cache = (
            dict(description_cache)
            if description_cache is not None
            else dict(self._description_cache)
        )
        parsed = parse_workday_board(company)
        if not parsed:
            return AdapterResult(
                errors=[f"workday: missing host/tenant/site for {company.get('name')}"],
                listing_complete=False,
                hydration_complete=False,
            )
        host, tenant, site = parsed
        list_url = _cxs_jobs_url(host, tenant, site)
        request_key = f"workday:{host}/{tenant}/{site}"
        result = AdapterResult(request_key=request_key)
        company_name = str(company.get("name") or site)

        # Serialize company lists process-wide (even if discover pool workers=2/3).
        # Start the company clock after the gate so queue wait does not burn
        # list_budget_s / company_budget_s for tenants waiting behind another board.
        with _company_list_gate():
            t0 = self._monotonic_fn()
            return self._fetch_company_serialized(
                company,
                host=host,
                tenant=tenant,
                site=site,
                list_url=list_url,
                request_key=request_key,
                result=result,
                company_name=company_name,
                t0=t0,
                local_cache=local_cache,
            )

    def _fetch_company_serialized(
        self,
        company: dict,
        *,
        host: str,
        tenant: str,
        site: str,
        list_url: str,
        request_key: str,
        result: AdapterResult,
        company_name: str,
        t0: float,
        local_cache: dict[str, dict[str, Any]],
    ) -> AdapterResult:
        try:
            # Heuristic: large Canadian banks/insurers — prefer serial pagination,
            # a bounded list-budget floor, and multi-query searchText merge
            # (developer + engineer) instead of a single keyword that drops
            # whole families.
            tenant_l = tenant.lower()
            list_queries: list[str] | None = None
            if tenant_l in _LARGE_LIST_TENANTS:
                self._apply_serial_list_pacing(hot=True)
                if (
                    self.list_budget_s is None
                    or self.list_budget_s < _LARGE_TENANT_LIST_BUDGET_S
                ):
                    self.list_budget_s = float(_LARGE_TENANT_LIST_BUDGET_S)
                # TD: empty searchText avoids server-side filtering quirks.
                if tenant_l == "td":
                    self.search_text = ""
                    list_queries = [""]
                elif (self.search_text or "").strip():
                    list_queries = [(self.search_text or "").strip()]
                else:
                    # Measured 2026-11-30 (CXS totals): RBC developer=28 engineer=114
                    # data=356 empty=739; BMO developer=28 engineer=60. Merge the
                    # engineering pair inside list budgets; full empty scans remain
                    # available via explicit search_text="" + complete mode.
                    list_queries = ["developer", "engineer"]
            elif tenant_l in _HOT_LIST_TENANTS:
                # Intact-sized boards: start serial + slow pacing so page-0 is
                # not zeroed by parallel CXS bursts / shared CDN 429s.
                self._apply_serial_list_pacing(hot=True)
                if tenant_l in _EMPTY_SEARCH_TECH_QUERY_TENANTS:
                    # Intact empty page-0 is mostly non-tech; R156363 appears
                    # under developer/engineer (same pair as large tenants).
                    if (self.search_text or "").strip():
                        list_queries = [(self.search_text or "").strip()]
                    else:
                        list_queries = ["developer", "engineer"]
            log.info(
                "workday start company=%s host=%s site=%s list_budget_s=%s "
                "detail_budget_s=%s ttl_s=%.0f force_refresh=%s cache_entries=%s "
                "list_queries=%s list_concurrency=%s throttle_level=%s",
                company_name,
                host,
                site,
                self.list_budget_s if self.list_budget_s is not None else "complete",
                self.detail_budget_s if self.detail_budget_s is not None else "complete",
                self.description_ttl_s,
                self.force_refresh,
                len(local_cache),
                list_queries if list_queries is not None else [self.search_text or ""],
                self.list_page_concurrency,
                self._list_throttle_level,
            )
            # Retry sleeps clamp to remaining list/detail budget (+ reserve).
            self._list_deadline_monotonic = (
                float(t0) + float(self.list_budget_s)
                if self.list_budget_s is not None
                else None
            )
            self._detail_deadline_monotonic = (
                float(t0) + float(self.detail_budget_s)
                if self.detail_budget_s is not None
                else None
            )
            listings = []
            list_status: int | None = None
            list_errors: list[str] = []
            list_meta: dict[str, Any] = {
                "pages": 0,
                "pages_ok": 0,
                "pages_failed": 0,
                "complete": True,
                "elapsed_s": 0.0,
                "http_requests": 0,
                "query_totals": {},
                "skipped_queries": [],
            }
            queries = list_queries if list_queries is not None else [self.search_text or ""]
            seen_paths: set[str] = set()
            for qi, q in enumerate(queries):
                self.search_text = q
                batch, status, errors, meta = self._paginate_listings(
                    list_url, started_at=t0, company_name=company_name
                )
                list_status = status if status is not None else list_status
                list_errors.extend(errors)
                list_meta["pages"] = int(list_meta["pages"]) + int(meta.get("pages") or 0)
                list_meta["pages_ok"] = int(list_meta["pages_ok"]) + int(
                    meta.get("pages_ok") or 0
                )
                list_meta["pages_failed"] = int(list_meta["pages_failed"]) + int(
                    meta.get("pages_failed") or 0
                )
                list_meta["http_requests"] = int(list_meta["http_requests"]) + int(
                    meta.get("http_requests") or 0
                )
                list_meta["elapsed_s"] = float(meta.get("elapsed_s") or 0.0)
                list_meta["complete"] = bool(list_meta["complete"]) and bool(
                    meta.get("complete", False)
                )
                list_meta["query_totals"][q or "(empty)"] = {
                    "unique_batch": len(batch),
                    "total_reported": meta.get("total_reported"),
                    "complete": meta.get("complete"),
                    "pages_ok": meta.get("pages_ok"),
                    "status": status,
                }
                for item in batch:
                    path = str(item.get("externalPath") or "")
                    key = path or str(
                        item.get("bulletFields") or item.get("title") or id(item)
                    )
                    if key in seen_paths:
                        continue
                    seen_paths.add(key)
                    listings.append(item)
                # Multi-query: if this query's page 0 never listed (still 429 after
                # retries) and returned 0 jobs, do not start the next searchText
                # in this pass — later company retry can try again after cooldown.
                if (
                    int(meta.get("pages_ok") or 0) == 0
                    and not batch
                    and status == 429
                    and qi + 1 < len(queries)
                ):
                    skipped = list(queries[qi + 1 :])
                    list_meta["skipped_queries"] = skipped
                    log.warning(
                        "workday skip remaining list queries company=%s after "
                        "searchText=%r page0 HTTP 429 with 0 jobs; skipped=%s",
                        company_name,
                        q,
                        skipped,
                    )
                    break
            if len(queries) > 1:
                log.info(
                    "workday multi-query company=%s queries=%s merged_unique=%s "
                    "per_query=%s skipped=%s",
                    company_name,
                    queries,
                    len(listings),
                    list_meta.get("query_totals"),
                    list_meta.get("skipped_queries") or [],
                )
            result.errors.extend(list_errors)
            result.list_pages = int(list_meta.get("pages") or 0)
            result.listing_complete = bool(list_meta.get("complete", False))
            result.timing["list_s"] = float(list_meta.get("elapsed_s") or 0.0)
            pages_ok = int(list_meta.get("pages_ok") or 0)
            pages_failed = int(list_meta.get("pages_failed") or 0)
            result.timing["list_pages_ok"] = float(pages_ok)
            result.timing["list_pages_failed"] = float(pages_failed)
            # Soft-ok for discover: any successful page yields jobs and must not
            # discard them. Only treat the board as failed when zero pages worked.
            if pages_ok == 0 and not listings:
                result.raw_status = list_status if list_status else 0
                result.listing_complete = False
                result.hydration_complete = False
                result.timing["list_rate_limited"] = (
                    1.0 if list_status == 429 else 0.0
                )
                return result
            # Downstream soft_ok requires raw_status == 200 when jobs exist.
            result.raw_status = 200
            if pages_failed > 0 or not result.listing_complete:
                result.listing_complete = False
                log.warning(
                    "workday list partial company=%s pages_ok=%s pages_failed=%s "
                    "jobs=%s",
                    company_name,
                    pages_ok,
                    pages_failed,
                    len(listings),
                )

            if self.max_jobs is not None:
                listings = listings[: self.max_jobs]

            log.info(
                "workday listed company=%s jobs=%s pages=%s complete=%s "
                "pages_ok=%s pages_failed=%s elapsed_s=%.1f",
                company_name,
                len(listings),
                result.list_pages,
                result.listing_complete,
                pages_ok,
                pages_failed,
                self._monotonic_fn() - t0,
            )

            details_by_path, hydrate_meta = self._hydrate_details(
                host,
                tenant,
                site,
                listings,
                company_name=company_name,
                started_at=self._monotonic_fn(),
                description_cache=local_cache,
            )
            result.details_cached = int(hydrate_meta.get("cached") or 0)
            result.details_fetched = int(hydrate_meta.get("fetched") or 0)
            result.details_requested = int(hydrate_meta.get("requested") or 0)
            result.hydration_complete = bool(hydrate_meta.get("complete", False))
            result.timing["detail_s"] = float(hydrate_meta.get("elapsed_s") or 0.0)
            result.timing["http_requests"] = int(
                hydrate_meta.get("http_requests") or 0
            ) + int(list_meta.get("http_requests") or 0)
            budget_hit = bool(hydrate_meta.get("budget_hit"))
            detail_failures = int(hydrate_meta.get("failures") or 0)
            detail_ok = result.details_fetched

            for listing in listings:
                if not isinstance(listing, dict):
                    continue
                detail: dict[str, Any] | None = None
                cached_desc: dict[str, Any] | None = None
                path_id = _job_path_id(str(listing.get("externalPath") or ""))
                if path_id and path_id in details_by_path:
                    detail, _derr = details_by_path[path_id]
                else:
                    cached_desc = lookup_description_cache(
                        local_cache, listing=listing, path_id=path_id
                    )
                job = normalize_workday_job(
                    company_name=company_name,
                    host=host,
                    site=site,
                    listing=listing,
                    detail=detail,
                )
                if job is None:
                    result.errors.append(
                        f"workday {company_name}: skipped posting without verifiable apply URL "
                        f"({listing.get('externalPath')!r})"
                    )
                    continue
                # Apply SQLite-cached complete description when detail was skipped.
                if (
                    not job.description_complete
                    and cached_desc
                    and cached_desc.get("description_complete")
                    and cached_desc.get("description")
                ):
                    job.description = str(cached_desc["description"])
                    job.description_complete = True
                    job.description_fetched_at = cached_desc.get("description_fetched_at")
                    list_loc = str(listing.get("locationsText") or "")
                    if cached_location_usable(cached_desc) and (
                        list_location_needs_detail(list_loc)
                        or not str(job.location_raw or "").strip()
                    ):
                        job.location_raw = (
                            str(cached_desc.get("location_raw") or job.location_raw)
                        )
                result.jobs.append(job)

            if detail_failures:
                result.errors.append(
                    f"workday {company_name}: {detail_failures} detail fetch(es) failed; "
                    "preserved prior descriptions where cached"
                )
            if budget_hit:
                result.errors.append(
                    f"workday {company_name}: detail budget "
                    f"({self.detail_budget_s:.0f}s) reached after {detail_ok} fetch(es) "
                    f"({result.details_cached} reused from cache); "
                    "remaining postings kept — re-run with mode=deep or "
                    "sources.workday_complete: true for full hydration"
                )
            if not result.listing_complete:
                result.errors.append(
                    f"workday {company_name}: listing pagination incomplete "
                    f"({len(listings)} jobs kept); will not mark missing jobs removed"
                )
            log.info(
                "workday done company=%s jobs=%s details_fetched=%s cached=%s "
                "failures=%s list_complete=%s hydrate_complete=%s elapsed_s=%.1f",
                company_name,
                len(result.jobs),
                result.details_fetched,
                result.details_cached,
                detail_failures,
                result.listing_complete,
                result.hydration_complete,
                self._monotonic_fn() - t0,
            )
            result.timing["total_s"] = self._monotonic_fn() - t0
            return result
        except Exception as exc:  # noqa: BLE001
            result.errors.append(f"workday {company_name}: {exc}")
            result.listing_complete = False
            result.hydration_complete = False
            log.warning(
                "workday exception company=%s elapsed_s=%.1f err=%s",
                company_name,
                self._monotonic_fn() - t0,
                exc,
            )
            return result

    def _hydrate_details(
        self,
        host: str,
        tenant: str,
        site: str,
        listings: list[dict[str, Any]],
        *,
        company_name: str = "",
        started_at: float | None = None,
        description_cache: dict[str, dict[str, Any]] | None = None,
    ) -> tuple[dict[str, tuple[dict[str, Any] | None, str | None]], dict[str, Any]]:
        """Fetch job details with cache reuse, bounded concurrency, and detail budget.

        Priority: missing geo (no usable cache) → never-seen → incomplete →
        TTL-stale. Fresh cache with resolved location is reused even when the
        list row is a multi-location stub (avoids daily re-downloads).
        """
        cache = (
            description_cache
            if description_cache is not None
            else self._description_cache
        )
        out: dict[str, tuple[dict[str, Any] | None, str | None]] = {}
        meta: dict[str, Any] = {
            "cached": 0,
            "fetched": 0,
            "requested": 0,
            "failures": 0,
            "budget_hit": False,
            "complete": True,
            "elapsed_s": 0.0,
            "http_requests": 0,
            "geo_reuse": 0,
            "geo_refresh": 0,
            "skipped_incomplete": 0,
        }
        if not self.fetch_details:
            meta["complete"] = True
            return out, meta

        new_ids: list[str] = []
        incomplete_ids: list[str] = []
        stale_ids: list[str] = []
        geo_first: list[str] = []
        seen: set[str] = set()
        now = time.time()

        for listing in listings:
            if not isinstance(listing, dict):
                continue
            path_id = _job_path_id(str(listing.get("externalPath") or ""))
            if not path_id or path_id in seen:
                continue
            seen.add(path_id)
            cached = lookup_description_cache(
                cache, listing=listing, path_id=path_id
            )
            needs_geo = list_location_needs_detail(
                str(listing.get("locationsText") or "")
            )
            fresh = (
                not self.force_refresh
                and description_cache_fresh(
                    cached, ttl_s=self.description_ttl_s, now=now
                )
            )
            if fresh:
                if list_location_contradicts_cache(listing, cached):
                    meta["geo_refresh"] += 1
                    geo_first.append(path_id)
                    continue
                if needs_geo and cached_location_usable(cached):
                    meta["cached"] += 1
                    meta["geo_reuse"] += 1
                    continue
                if needs_geo:
                    geo_first.append(path_id)
                    continue
                meta["cached"] += 1
                continue
            if cached is None:
                (geo_first if needs_geo else new_ids).append(path_id)
            elif not cached.get("description_complete"):
                # Known-incomplete rows come from prior detail-budget stops.
                # Re-downloading them every warm run burns the budget again and
                # dominates wall-clock. Catch up via force_refresh / mode=deep.
                if self.force_refresh:
                    incomplete_ids.append(path_id)
                else:
                    meta["cached"] += 1
                    meta["skipped_incomplete"] = int(meta.get("skipped_incomplete") or 0) + 1
            else:
                stale_ids.append(path_id)

        path_ids = geo_first + new_ids + incomplete_ids + stale_ids
        meta["requested"] = len(path_ids)
        if not path_ids:
            meta["elapsed_s"] = self._monotonic_fn() - (started_at or self._monotonic_fn())
            return out, meta

        t0 = started_at if started_at is not None else self._monotonic_fn()
        budget = self.detail_budget_s

        def _over_budget() -> bool:
            return budget is not None and (self._monotonic_fn() - t0) >= budget

        def _record(path_id: str, pair: tuple[dict[str, Any] | None, str | None]) -> None:
            out[path_id] = pair
            meta["http_requests"] += 1
            detail, err = pair
            if err:
                meta["failures"] += 1
            elif detail:
                meta["fetched"] += 1

        workers = min(self.detail_concurrency, len(path_ids))
        if workers == 1:
            for i, path_id in enumerate(path_ids):
                if _over_budget():
                    meta["budget_hit"] = True
                    meta["complete"] = False
                    log.info(
                        "workday detail budget stop company=%s after=%s/%s",
                        company_name,
                        i,
                        len(path_ids),
                    )
                    break
                _record(path_id, self._fetch_detail(host, tenant, site, path_id))
        else:
            wave = max(workers * 2, workers)
            idx = 0
            while idx < len(path_ids):
                if _over_budget():
                    meta["budget_hit"] = True
                    meta["complete"] = False
                    log.info(
                        "workday detail budget stop company=%s after=%s/%s",
                        company_name,
                        len(out),
                        len(path_ids),
                    )
                    break
                chunk = path_ids[idx : idx + wave]
                idx += len(chunk)
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = {
                        pool.submit(self._fetch_detail, host, tenant, site, path_id): path_id
                        for path_id in chunk
                    }
                    for fut in as_completed(futures):
                        path_id = futures[fut]
                        try:
                            _record(path_id, fut.result())
                        except Exception as exc:  # noqa: BLE001
                            _record(path_id, (None, str(exc)))
                if (idx // wave) % 5 == 0 or idx >= len(path_ids):
                    log.info(
                        "workday details progress company=%s done=%s/%s "
                        "cached=%s geo_reuse=%s elapsed_s=%.1f",
                        company_name,
                        len(out),
                        len(path_ids),
                        meta["cached"],
                        meta["geo_reuse"],
                        self._monotonic_fn() - t0,
                    )

        if meta["budget_hit"] or meta["failures"]:
            meta["complete"] = meta["complete"] and not meta["budget_hit"]
        meta["elapsed_s"] = self._monotonic_fn() - t0
        return out, meta

    def _fetch_list_page(
        self, list_url: str, offset: int, *, pace: bool = False
    ) -> tuple[int, int | None, list[dict[str, Any]], int | None, str | None]:
        """Return ``(offset, status, postings, total, error)`` for one CXS page.

        Retries 429/5xx and transient network errors with bounded exponential
        backoff + jitter, honoring Retry-After when present. Any 429 also
        escalates this adapter's list throttle (concurrency → 1, slower pace).
        """
        # Pace when asked (parallel workers) or whenever we are already in a
        # slowed serial/hot/throttled mode — including before offset 0.
        if pace or self.list_page_concurrency <= 1 or self._list_throttle_level > 0:
            self._pace_list_page()
        payload = {
            "appliedFacets": {},
            "limit": self.page_size,
            "offset": offset,
            "searchText": self.search_text or "",
        }
        # Extract host/tenant/site for headers + targeted debug logging.
        try:
            # https://{host}/wday/cxs/{tenant}/{site}/jobs
            _host = list_url.split("://", 1)[1].split("/", 1)[0]
            parts = list_url.split("/wday/cxs/", 1)[1].split("/", 2)
            _tenant = parts[0].lower()
            _site = parts[1]
        except Exception:
            _host = ""
            _tenant = ""
            _site = ""

        def _do() -> HttpResponse:
            with _http_gate():
                return self.client.post(
                    list_url,
                    json_body=payload,
                    headers=_cxs_browser_headers(
                        _host, _site, method="POST"
                    ),
                )

        def _note_retryable(status: int) -> None:
            if status == 429:
                self._on_list_rate_limit(status=status)
            elif self.list_page_concurrency > 1:
                self.list_page_concurrency = 1
                self._list_page_pace_s = _SERIAL_PAGE_PACE_S

        try:
            resp = _http_with_retry(
                f"list offset={offset}",
                _do,
                sleep_fn=self._sleep_fn,
                on_retryable=_note_retryable,
                deadline_monotonic=self._list_deadline_monotonic,
                monotonic_fn=self._monotonic_fn,
            )
        except Exception as exc:  # noqa: BLE001
            return offset, None, [], None, str(exc)
        if resp.status_code != 200:
            if _tenant in {"td"}:
                log.info(
                    "workday list page tenant=%s site=%s offset=%s status=%s payload=%s",
                    _tenant,
                    _site,
                    offset,
                    resp.status_code,
                    {
                        "limit": self.page_size,
                        "offset": offset,
                        "searchText": self.search_text or "",
                    },
                )
            return offset, resp.status_code, [], None, f"HTTP {resp.status_code}"
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return offset, resp.status_code, [], None, f"invalid JSON ({exc})"
        if not isinstance(data, dict):
            return offset, resp.status_code, [], None, "unexpected payload type"
        raw_total = data.get("total")
        total = int(raw_total) if isinstance(raw_total, int) and raw_total >= 0 else None
        batch = data.get("jobPostings") or []
        postings = (
            [item for item in batch if isinstance(item, dict)]
            if isinstance(batch, list)
            else []
        )
        if _tenant in {"td"}:
            log.info(
                "workday list page tenant=%s site=%s offset=%s postings=%s "
                "total_field=%s payload=%s",
                _tenant,
                _site,
                offset,
                len(postings),
                total,
                {
                    "limit": self.page_size,
                    "offset": offset,
                    "searchText": self.search_text or "",
                },
            )
        return offset, resp.status_code, postings, total, None

    def _paginate_listings(
        self,
        list_url: str,
        *,
        started_at: float | None = None,
        company_name: str = "",
    ) -> tuple[list[dict[str, Any]], int | None, list[str], dict[str, Any]]:
        """Paginate CXS job list.

        Page 0 is always sequential (discovers ``total``). Remaining offsets are
        fetched with bounded concurrency when ``total`` is known — large boards
        otherwise spend minutes on serial ~5s RTTs. Results are deduplicated by
        ``externalPath``. Coverage shortfalls and page failures mark
        ``complete=False`` so missing jobs are not falsely removed. Successful
        pages are kept even when sibling pages fail after retries.
        """
        errors: list[str] = []
        listings: list[dict[str, Any]] = []
        seen_paths: set[str] = set()
        last_status: int | None = None
        pages = 0
        pages_ok = 0
        pages_failed = 0
        http_requests = 0
        t0 = started_at if started_at is not None else self._monotonic_fn()
        complete = False
        total: int | None = None

        def _over_budget() -> bool:
            return (
                self.list_budget_s is not None
                and (self._monotonic_fn() - t0) >= self.list_budget_s
            )

        def _absorb(batch: list[dict[str, Any]]) -> None:
            for item in batch:
                path = str(item.get("externalPath") or "")
                key = path or str(
                    item.get("bulletFields") or item.get("title") or id(item)
                )
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                listings.append(item)

        def _record_page(
            status: int | None, err: str | None, *, count_http: bool = True
        ) -> None:
            nonlocal pages, pages_ok, pages_failed, http_requests, last_status
            pages += 1
            if count_http:
                http_requests += 1
            if status is not None:
                last_status = status
            if err:
                pages_failed += 1
            else:
                pages_ok += 1

        # --- page 0 ---
        if _over_budget():
            errors.append(
                f"workday list pagination budget ({self.list_budget_s:.0f}s) "
                "reached before first page"
            )
            meta = {
                "pages": 0,
                "pages_ok": 0,
                "pages_failed": 0,
                "complete": False,
                "elapsed_s": self._monotonic_fn() - t0,
                "total_reported": None,
                "http_requests": 0,
            }
            return listings, None, errors, meta

        offset0, status0, batch0, total0, err0 = self._fetch_list_page(list_url, 0)
        # Each _fetch_list_page call is one logical page (retries are internal).
        _record_page(status0, err0)
        if err0:
            errors.append(f"workday list at offset {offset0}: {err0}")
            meta = {
                "pages": pages,
                "pages_ok": pages_ok,
                "pages_failed": pages_failed,
                "complete": False,
                "elapsed_s": self._monotonic_fn() - t0,
                "total_reported": total0,
                "http_requests": http_requests,
            }
            return listings, last_status, errors, meta
        total = total0
        # Fallback: when searchText is set and first page is empty, retry once without it.
        if (not batch0) and (total0 in (0, None)) and (self.search_text or "").strip():
            saved_q = self.search_text
            self.search_text = ""
            try:
                _off2, st2, batch2, tot2, err2 = self._fetch_list_page(list_url, 0)
                http_requests += 1
                pages += 1
                if not err2 and st2 == 200 and batch2:
                    batch0, total = batch2, tot2
                    last_status = st2
                    # Count the successful fallback as the page-0 success.
                    pages_ok = max(pages_ok, 1)
                    pages_failed = max(0, pages_failed - 1)
                else:
                    last_status = st2 if st2 is not None else last_status
            finally:
                self.search_text = saved_q
        _absorb(batch0)
        if not batch0:
            complete = True
        elif total is not None and len(listings) >= total:
            complete = True
        elif len(batch0) < self.page_size:
            complete = True

        # --- remaining pages ---
        if not complete and total is not None and total > self.page_size:
            # Cap offsets to safety limit
            max_jobs = min(total, 5000)
            offsets = list(range(self.page_size, max_jobs, self.page_size))
            if total > 5000:
                errors.append("workday list capped at 5000-job safety limit")
            workers = min(self.list_page_concurrency, len(offsets))
            # Serial pagination with polite jitter between pages
            if workers <= 1 or _over_budget():
                for offset in offsets:
                    if _over_budget():
                        errors.append(
                            f"workday list pagination budget ({self.list_budget_s:.0f}s) "
                            f"reached at offset {offset}; keeping {len(listings)} listings"
                        )
                        complete = False
                        break
                    # Pacing lives in _fetch_list_page (serial/hot/throttle-aware).
                    _off, st, batch, _tot, err = self._fetch_list_page(list_url, offset)
                    _record_page(st, err)
                    if err:
                        errors.append(f"workday list at offset {offset}: {err}")
                        complete = False
                        # Keep prior pages; continue so later offsets may still succeed.
                        continue
                    if not batch:
                        complete = True
                        break
                    _absorb(batch)
                    if len(batch) < self.page_size:
                        complete = True
                        break
                else:
                    if pages_failed:
                        complete = False
                    else:
                        complete = len(listings) >= int(total * 0.95)
            else:
                # Bounded parallel offset fetch; assemble in offset order for stability.
                by_offset: dict[int, list[dict[str, Any]]] = {}
                any_failed = False
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futs = {
                        pool.submit(
                            self._fetch_list_page, list_url, off, pace=True
                        ): off
                        for off in offsets
                    }
                    for fut in as_completed(futs):
                        if _over_budget():
                            any_failed = True
                            for pending in futs:
                                pending.cancel()
                            errors.append(
                                f"workday list pagination budget ({self.list_budget_s:.0f}s) "
                                f"reached; keeping {len(listings)} listings"
                            )
                            break
                        off, st, batch, _tot, err = fut.result()
                        _record_page(st, err)
                        if err:
                            any_failed = True
                            errors.append(f"workday list at offset {off}: {err}")
                            continue
                        by_offset[off] = batch
                for off in sorted(by_offset):
                    _absorb(by_offset[off])
                # Coverage gate: parallel pages can race with board churn.
                if any_failed or pages_failed:
                    complete = False
                elif total > 5000:
                    complete = False
                elif len(listings) >= int(total * 0.95):
                    complete = True
                else:
                    complete = False
                    errors.append(
                        f"workday list coverage shortfall "
                        f"({len(listings)} unique vs total={total}); "
                        "will not mark missing jobs removed"
                    )
                log.info(
                    "workday list parallel pages=%s unique=%s total=%s "
                    "workers=%s complete=%s pages_ok=%s pages_failed=%s "
                    "elapsed_s=%.1f",
                    pages,
                    len(listings),
                    total,
                    workers,
                    complete,
                    pages_ok,
                    pages_failed,
                    self._monotonic_fn() - t0,
                )
        elif not complete:
            # Unknown total — fall back to sequential walk.
            offset = len(listings)
            while True:
                if _over_budget():
                    errors.append(
                        f"workday list pagination budget ({self.list_budget_s:.0f}s) "
                        f"reached at offset {offset}; keeping {len(listings)} listings"
                    )
                    complete = False
                    break
                if offset >= 5000:
                    errors.append("workday list stopped at 5000-job safety cap")
                    complete = False
                    break
                _off, st, batch, tot, err = self._fetch_list_page(list_url, offset)
                _record_page(st, err)
                if tot is not None:
                    total = tot
                if err:
                    errors.append(f"workday list at offset {offset}: {err}")
                    complete = False
                    break
                if not batch:
                    complete = True
                    break
                before = len(listings)
                _absorb(batch)
                offset += len(batch)
                if len(batch) < self.page_size or (
                    total is not None and len(listings) >= total
                ):
                    complete = True
                    break
                if len(listings) == before:
                    complete = True
                    break

        meta = {
            "pages": pages,
            "pages_ok": pages_ok,
            "pages_failed": pages_failed,
            "complete": complete and pages_failed == 0,
            "elapsed_s": self._monotonic_fn() - t0,
            "total_reported": total,
            "http_requests": http_requests,
            "unique_jobs": len(listings),
        }
        return listings, last_status, errors, meta

    def _fetch_detail(
        self, host: str, tenant: str, site: str, path_id: str
    ) -> tuple[dict[str, Any] | None, str | None]:
        url = _cxs_job_url(host, tenant, site, path_id)

        def _do() -> HttpResponse:
            with _http_gate():
                return self.client.get(
                    url,
                    headers=_cxs_browser_headers(
                        host, site, method="GET", path_id=path_id
                    ),
                )

        try:
            resp = _http_with_retry(
                f"detail path={path_id}",
                _do,
                sleep_fn=self._sleep_fn,
                deadline_monotonic=self._detail_deadline_monotonic,
                monotonic_fn=self._monotonic_fn,
            )
        except Exception as exc:  # noqa: BLE001
            return None, str(exc)
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}"
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return None, f"invalid JSON ({exc})"
        if not isinstance(data, dict):
            return None, "unexpected detail payload"
        return data, None
