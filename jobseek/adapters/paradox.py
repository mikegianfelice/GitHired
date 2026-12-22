"""Paradox public career-site adapter (SSR HTML + JSON-LD).

Paradox career sites ship listing metadata in ``window.__PRELOAD_STATE__`` and
full job descriptions in schema.org ``JobPosting`` JSON-LD on detail pages.
CDN/script markers (``cdn.sites.paradox.ai``, ``olivia.paradox.ai``) identify
the platform. This adapter only fetches publicly rendered HTML — it does not
call Workday CXS or attempt challenge bypasses.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit

from jobseek.adapters.base import AdapterResult
from jobseek.filters.salary import (
    apply_salary_info_to_raw,
    currency_hint_from_location,
    extract_salary_from_text,
    strip_html,
)
from jobseek.http_client import RateLimitedClient
from jobseek.identity import strip_workday_apply_suffix
from jobseek.models import RawJob

logger = logging.getLogger("jobseek.adapters.paradox")

_PRELOAD_ASSIGN = re.compile(r"window\.__PRELOAD_STATE__\s*=\s*", re.I)
_JSON_LD = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.I | re.S,
)
_PARADOX_MARKERS = (
    "cdn.sites.paradox.ai",
    "cdn.sites.stg.paradox.ai",
    "olivia.paradox.ai",
    "__PRELOAD_STATE__",
    "paradox-prod-careersites",
)

_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 50
_DEFAULT_MAX_PAGES = 40
_DEFAULT_DETAIL_BUDGET_S = 180.0
_DEFAULT_LIST_BUDGET_S = 120.0
_DEFAULT_DESCRIPTION_TTL_S = 7 * 24 * 3600


def is_paradox_html(html: str) -> bool:
    """Return True when HTML clearly belongs to a Paradox career site."""
    if not html:
        return False
    lower = html.casefold()
    return any(marker.casefold() in lower for marker in _PARADOX_MARKERS)


def parse_paradox_base(company: dict[str, Any]) -> str | None:
    """Resolve the public career-site origin for a company row."""
    for key in ("paradox_base_url", "careers_url", "board_token", "site_slug"):
        raw = (company.get(key) or "").strip()
        if not raw:
            continue
        if "://" not in raw:
            raw = "https://" + raw.lstrip("/")
        parts = urlsplit(raw)
        if not parts.netloc:
            continue
        # board_token may be host-only or host/path; keep origin only.
        return f"{parts.scheme or 'https'}://{parts.netloc.lower()}"
    return None


def extract_preload_state(html: str) -> dict[str, Any] | None:
    """Parse ``window.__PRELOAD_STATE__ = {...}`` from SSR HTML."""
    match = _PRELOAD_ASSIGN.search(html or "")
    if not match:
        return None
    start = match.end()
    depth = 0
    in_str = False
    esc = False
    for idx, ch in enumerate(html[start:], start):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    payload = json.loads(html[start : idx + 1])
                except json.JSONDecodeError:
                    return None
                return payload if isinstance(payload, dict) else None
    return None


def extract_jobposting_ld(html: str) -> dict[str, Any] | None:
    """Return the first schema.org JobPosting JSON-LD object, if present."""
    for match in _JSON_LD.finditer(html or ""):
        raw = (match.group(1) or "").strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        candidates = payload if isinstance(payload, list) else [payload]
        for item in candidates:
            if not isinstance(item, dict):
                continue
            typ = item.get("@type")
            types = typ if isinstance(typ, list) else [typ]
            if any(str(t).casefold() == "jobposting" for t in types if t):
                return item
    return None


def _format_location(loc: dict[str, Any]) -> str | None:
    city = (loc.get("city") or "").strip()
    state = (loc.get("stateAbbr") or loc.get("state") or "").strip()
    country = (loc.get("country") or loc.get("countryAbbr") or "").strip()
    parts = [p for p in (city, state, country) if p]
    if parts:
        return ", ".join(parts)
    text = (loc.get("cityStateAbbr") or loc.get("cityState") or loc.get("locationParsedText") or "").strip()
    return text or None


def locations_from_listing(item: dict[str, Any]) -> str | None:
    """Build a location string from Paradox list/detail location objects."""
    locs = item.get("locations")
    if not isinstance(locs, list) or not locs:
        return None
    formatted: list[str] = []
    remote = bool(item.get("isRemote"))
    for loc in locs:
        if not isinstance(loc, dict):
            continue
        if loc.get("isRemote"):
            remote = True
        text = _format_location(loc)
        if text and text not in formatted:
            formatted.append(text)
    if not formatted and remote:
        return "Remote"
    if not formatted:
        return None
    out = "; ".join(formatted)
    if remote and "remote" not in out.casefold():
        out = f"{out} (Remote)"
    return out


def locations_from_jobposting(ld: dict[str, Any]) -> str | None:
    """Build location text from JobPosting JSON-LD."""
    raw = ld.get("jobLocation")
    places = raw if isinstance(raw, list) else ([raw] if isinstance(raw, dict) else [])
    formatted: list[str] = []
    for place in places:
        if not isinstance(place, dict):
            continue
        addr = place.get("address") if isinstance(place.get("address"), dict) else place
        if not isinstance(addr, dict):
            continue
        parts = [
            (addr.get("addressLocality") or "").strip(),
            (addr.get("addressRegion") or "").strip(),
            (addr.get("addressCountry") or "").strip(),
        ]
        text = ", ".join(p for p in parts if p)
        if text and text not in formatted:
            formatted.append(text)
    if not formatted:
        return None
    out = "; ".join(formatted)
    loc_type = str(ld.get("jobLocationType") or "")
    if "TELECOMMUTE" in loc_type.upper() and "remote" not in out.casefold():
        out = f"{out} (Remote)"
    return out


def work_arrangement_hint(item: dict[str, Any], description: str | None) -> str | None:
    """Surface remote/hybrid signals without inventing eligibility."""
    flags: list[str] = []
    if item.get("isRemote") is True:
        flags.append("Remote")
    locs = item.get("locations") if isinstance(item.get("locations"), list) else []
    if any(isinstance(loc, dict) and loc.get("isRemote") for loc in locs):
        if "Remote" not in flags:
            flags.append("Remote")
    blob = (description or "").casefold()
    if "hybrid" in blob and "Hybrid" not in flags:
        flags.append("Hybrid")
    if "remote" in blob and "Remote" not in flags:
        flags.append("Remote")
    return ", ".join(flags) if flags else None


def _absolute_job_url(base: str, item: dict[str, Any], req_id: str) -> str:
    original = (item.get("originalURL") or item.get("originalUrl") or "").strip()
    if original.startswith("http"):
        return original.split("?")[0].rstrip("/")
    if original:
        return urljoin(base.rstrip("/") + "/", original.lstrip("/")).split("?")[0].rstrip("/")
    # Fall back to /job/{req}
    if req_id:
        return f"{base.rstrip('/')}/job/{quote(req_id)}"
    return base.rstrip("/")


def _apply_url(item: dict[str, Any], job_url: str) -> str:
    apply = (item.get("applyURL") or item.get("applyUrl") or "").strip()
    if apply.startswith("http"):
        # Paradox applyURL is often the Workday posting URL with a trailing
        # /apply — strip it so stored/exported apply_url matches historical
        # Workday ids (public_id hashes company|title|apply_url).
        return strip_workday_apply_suffix(apply)
    return job_url


def _requisition_id(item: dict[str, Any], ld: dict[str, Any] | None = None) -> str | None:
    for key in ("requisitionID", "requisitionId", "reference"):
        val = item.get(key)
        if val and str(val).strip():
            return str(val).strip()
    if ld:
        ident = ld.get("identifier")
        if isinstance(ident, dict) and ident.get("value"):
            return str(ident["value"]).strip()
        if isinstance(ident, str) and ident.strip():
            return ident.strip()
    return None


def _posted_date(item: dict[str, Any], ld: dict[str, Any] | None) -> str | None:
    if ld:
        posted = ld.get("datePosted")
        if isinstance(posted, str) and re.match(r"^\d{4}-\d{2}-\d{2}", posted):
            return posted[:10]
    for key in ("postedDate", "datePosted", "publishedAt"):
        val = item.get(key)
        if isinstance(val, str) and re.match(r"^\d{4}-\d{2}-\d{2}", val):
            return val[:10]
    return None


def _employer_name(company_name: str, item: dict[str, Any], ld: dict[str, Any] | None) -> str:
    if ld:
        org = ld.get("hiringOrganization")
        if isinstance(org, dict):
            name = (org.get("name") or "").strip()
            if name:
                return name
    brand = (item.get("brandName") or "").strip()
    if brand:
        return brand
    return company_name


def build_list_url(
    base: str,
    *,
    page_number: int,
    page_size: int,
    filters: dict[str, list[str]] | None = None,
) -> str:
    """Build a Paradox jobs list URL with optional facet filters."""
    params: list[tuple[str, str]] = [
        ("page_number", str(max(1, page_number))),
        ("page_size", str(max(1, min(page_size, _MAX_PAGE_SIZE)))),
    ]
    for field, values in (filters or {}).items():
        if not field or not isinstance(values, list):
            continue
        for idx, value in enumerate(values):
            text = str(value).strip()
            if not text:
                continue
            params.append((f"filter[{field}][{idx}]", text))
    return f"{base.rstrip('/')}/jobs?{urlencode(params)}"


def description_cache_fresh(
    entry: dict[str, Any] | None,
    *,
    ttl_s: float,
    now: datetime | None = None,
) -> bool:
    if not entry or not entry.get("description_complete"):
        return False
    if not (entry.get("description") or "").strip():
        return False
    fetched = entry.get("description_fetched_at")
    if not fetched or ttl_s <= 0:
        return True
    try:
        fetched_dt = datetime.strptime(str(fetched), "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return True
    now = now or datetime.now(timezone.utc)
    return (now - fetched_dt).total_seconds() <= ttl_s


def lookup_description_cache(
    cache: dict[str, dict[str, Any]] | None,
    *,
    ats_job_id: str | None,
    path_id: str | None = None,
) -> dict[str, Any] | None:
    if not cache:
        return None
    if ats_job_id and ats_job_id in cache:
        return cache[ats_job_id]
    if path_id and path_id in cache:
        return cache[path_id]
    return None


def normalize_paradox_job(
    *,
    company_name: str,
    base: str,
    listing: dict[str, Any],
    detail_html: str | None = None,
    detail_ld: dict[str, Any] | None = None,
) -> RawJob | None:
    """Normalize a Paradox list row (+ optional detail) into a RawJob."""
    title = (listing.get("title") or "").strip()
    req_id = _requisition_id(listing, detail_ld)
    if not title or not req_id:
        return None

    job_url = _absolute_job_url(base, listing, req_id)
    apply_url = _apply_url(listing, job_url)

    ld = detail_ld
    if ld is None and detail_html:
        ld = extract_jobposting_ld(detail_html)

    if ld and (ld.get("title") or "").strip():
        title = str(ld.get("title")).strip() or title

    description = None
    if ld and isinstance(ld.get("description"), str):
        description = strip_html(ld["description"]).strip() or None
    if not description and detail_html:
        # Fallback: SSR description div when JSON-LD is missing.
        match = re.search(
            r'class=["\'][^"\']*\bdescription\b[^"\']*["\'][^>]*>(.*?)</div>',
            detail_html,
            re.I | re.S,
        )
        if match:
            description = strip_html(match.group(1)).strip() or None

    location_raw = locations_from_listing(listing)
    if not location_raw and ld:
        location_raw = locations_from_jobposting(ld)

    arrangement = work_arrangement_hint(listing, description)
    if arrangement and location_raw and arrangement.casefold() not in location_raw.casefold():
        location_raw = f"{location_raw} ({arrangement})"
    elif arrangement and not location_raw:
        location_raw = arrangement

    posted = _posted_date(listing, ld)

    salary_raw = smin = smax = scur = None
    if description:
        hint = currency_hint_from_location(location_raw)
        info = extract_salary_from_text(
            description,
            currency_hint=hint,
            location_hint=location_raw,
        )
        salary_raw, smin, smax, scur = apply_salary_info_to_raw(info=info)

    complete = bool(description)
    fetched_at = (
        datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if complete else None
    )

    payload: dict[str, Any] = {"listing": listing}
    if ld is not None:
        payload["jobposting"] = {k: v for k, v in ld.items() if k != "description"}
        if description:
            payload["jobposting"]["description_len"] = len(description)
        brand = _employer_name(company_name, listing, ld)
        if brand and brand != company_name:
            payload["hiring_organization"] = brand

    return RawJob(
        company=company_name,
        title=title,
        url=job_url,
        apply_url=apply_url,
        source="paradox",
        ats_provider="paradox",
        ats_job_id=req_id,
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


class ParadoxAdapter:
    """Reusable Paradox career-site adapter (listing pagination + detail JSON-LD)."""

    name = "paradox"

    def __init__(
        self,
        client: RateLimitedClient | None = None,
        *,
        page_size: int = _DEFAULT_PAGE_SIZE,
        max_pages: int = _DEFAULT_MAX_PAGES,
        fetch_details: bool = True,
        list_budget_s: float | None = _DEFAULT_LIST_BUDGET_S,
        detail_budget_s: float | None = _DEFAULT_DETAIL_BUDGET_S,
        description_ttl_s: float = _DEFAULT_DESCRIPTION_TTL_S,
        description_cache: dict[str, dict[str, Any]] | None = None,
        min_interval_s: float | None = None,
    ) -> None:
        self.client = client or RateLimitedClient(
            min_interval_s=min_interval_s if min_interval_s is not None else 0.75
        )
        self.page_size = max(1, min(int(page_size), _MAX_PAGE_SIZE))
        self.max_pages = max(1, int(max_pages))
        self.fetch_details = bool(fetch_details)
        self.list_budget_s = list_budget_s
        self.detail_budget_s = detail_budget_s
        self.description_ttl_s = float(description_ttl_s)
        self._description_cache = dict(description_cache or {})

    def set_description_cache(self, cache: dict[str, dict[str, Any]] | None) -> None:
        self._description_cache = dict(cache or {})

    def fetch_detail_html(self, url: str) -> tuple[str | None, str | None, int | None]:
        """Fetch one job detail HTML page. Returns (html, error, status)."""
        try:
            resp = self.client.get(url)
        except Exception as exc:  # noqa: BLE001
            return None, str(exc), None
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}", resp.status_code
        text = resp.text or ""
        if not text.strip():
            return None, "empty body", resp.status_code
        return text, None, resp.status_code

    def _company_filters(self, company: dict[str, Any]) -> dict[str, list[str]] | None:
        raw = company.get("paradox_filters") or company.get("filters")
        if not isinstance(raw, dict):
            return None
        out: dict[str, list[str]] = {}
        for key, value in raw.items():
            if isinstance(value, list):
                vals = [str(v).strip() for v in value if str(v).strip()]
            elif value is None:
                vals = []
            else:
                vals = [str(value).strip()] if str(value).strip() else []
            if vals:
                out[str(key)] = vals
        return out or None

    def fetch_company(
        self,
        company: dict[str, Any],
        *,
        description_cache: dict[str, dict[str, Any]] | None = None,
    ) -> AdapterResult:
        base = parse_paradox_base(company)
        company_name = str(company.get("name") or "").strip() or "Unknown"
        if not base:
            return AdapterResult(
                errors=[f"paradox: missing careers_url/board_token for {company_name}"]
            )

        page_size = int(company.get("paradox_page_size") or self.page_size)
        page_size = max(1, min(page_size, _MAX_PAGE_SIZE))
        max_pages = int(company.get("paradox_max_pages") or self.max_pages)
        max_pages = max(1, max_pages)
        fetch_details = company.get("paradox_fetch_details")
        if fetch_details is None:
            fetch_details = self.fetch_details
        else:
            fetch_details = bool(fetch_details)

        filters = self._company_filters(company)
        local_cache = (
            dict(description_cache)
            if description_cache is not None
            else dict(self._description_cache)
        )

        result = AdapterResult(request_key=f"paradox:{urlsplit(base).netloc}")
        list_t0 = time.monotonic()
        listings: list[dict[str, Any]] = []
        total_job: int | None = None
        paradox_confirmed = False

        try:
            for page in range(1, max_pages + 1):
                if self.list_budget_s is not None and (time.monotonic() - list_t0) > self.list_budget_s:
                    result.errors.append(
                        f"paradox {company_name}: list budget exceeded after {page - 1} page(s)"
                    )
                    result.listing_complete = False
                    break

                url = build_list_url(
                    base, page_number=page, page_size=page_size, filters=filters
                )
                try:
                    resp = self.client.get(url)
                except Exception as exc:  # noqa: BLE001
                    result.errors.append(f"paradox {company_name}: {exc}")
                    result.listing_complete = False
                    break

                result.raw_status = resp.status_code
                result.list_pages = page
                if resp.status_code != 200:
                    result.errors.append(
                        f"paradox {company_name}: HTTP {resp.status_code} on list page {page}"
                    )
                    result.listing_complete = False
                    break

                html = resp.text or ""
                if page == 1 and is_paradox_html(html):
                    paradox_confirmed = True
                state = extract_preload_state(html)
                if not isinstance(state, dict):
                    result.errors.append(
                        f"paradox {company_name}: missing __PRELOAD_STATE__ on page {page}"
                    )
                    result.listing_complete = False
                    break

                job_search = state.get("jobSearch")
                if not isinstance(job_search, dict):
                    result.errors.append(
                        f"paradox {company_name}: jobSearch missing on page {page}"
                    )
                    result.listing_complete = False
                    break

                if total_job is None:
                    try:
                        total_job = int(job_search.get("totalJob") or 0)
                    except (TypeError, ValueError):
                        total_job = None

                jobs = job_search.get("jobs") or []
                if not isinstance(jobs, list):
                    result.errors.append(
                        f"paradox {company_name}: jobs not a list on page {page}"
                    )
                    result.listing_complete = False
                    break

                if not jobs:
                    result.listing_complete = True
                    break

                for item in jobs:
                    if isinstance(item, dict):
                        listings.append(item)

                if len(jobs) < page_size:
                    result.listing_complete = True
                    break
                if total_job is not None and len(listings) >= total_job:
                    result.listing_complete = True
                    break
            else:
                # Hit max_pages without exhausting the board.
                if total_job is not None and len(listings) >= total_job:
                    result.listing_complete = True
                else:
                    result.listing_complete = False
                    result.errors.append(
                        f"paradox {company_name}: hit max_pages={max_pages} "
                        f"with {len(listings)}/{total_job if total_job is not None else '?'} jobs"
                    )
        finally:
            result.timing["list_s"] = round(time.monotonic() - list_t0, 2)

        if not paradox_confirmed and listings:
            # Listings parsed implies Paradox state shape even if marker scan missed.
            paradox_confirmed = True
        result.timing["paradox_confirmed"] = 1.0 if paradox_confirmed else 0.0
        if total_job is not None:
            result.timing["total_job"] = float(total_job)

        detail_t0 = time.monotonic()
        details_cached = 0
        details_fetched = 0
        details_requested = 0
        detail_failures = 0

        for listing in listings:
            req_id = _requisition_id(listing)
            job_url = _absolute_job_url(base, listing, req_id or "")
            path_id = job_url.rstrip("/").split("/")[-1] if job_url else None

            cached = lookup_description_cache(
                local_cache, ats_job_id=req_id, path_id=path_id
            )
            detail_html = None
            detail_ld = None

            if (
                cached
                and description_cache_fresh(cached, ttl_s=self.description_ttl_s)
                and (cached.get("description") or "").strip()
            ):
                details_cached += 1
                # Reuse cached description without a detail HTTP call.
                raw = normalize_paradox_job(
                    company_name=company_name,
                    base=base,
                    listing=listing,
                )
                if raw is None:
                    continue
                raw.description = str(cached.get("description") or "")
                raw.description_complete = True
                raw.description_fetched_at = cached.get("description_fetched_at")
                if not raw.location_raw and cached.get("location_raw"):
                    raw.location_raw = cached.get("location_raw")
                # Re-run salary extraction on cached body.
                hint = currency_hint_from_location(raw.location_raw)
                info = extract_salary_from_text(
                    raw.description or "",
                    currency_hint=hint,
                    location_hint=raw.location_raw,
                )
                raw.salary_raw, raw.salary_min, raw.salary_max, raw.salary_currency = (
                    apply_salary_info_to_raw(info=info)
                )
                result.jobs.append(raw)
                continue

            if fetch_details:
                if (
                    self.detail_budget_s is not None
                    and (time.monotonic() - detail_t0) > self.detail_budget_s
                ):
                    result.hydration_complete = False
                    # Persist list-only row; enrich can finish later.
                    raw = normalize_paradox_job(
                        company_name=company_name, base=base, listing=listing
                    )
                    if raw is not None:
                        result.jobs.append(raw)
                    continue

                details_requested += 1
                html, err, _status = self.fetch_detail_html(job_url)
                if err or not html:
                    detail_failures += 1
                    result.errors.append(
                        f"paradox {company_name}: detail {req_id or job_url}: {err or 'empty'}"
                    )
                    raw = normalize_paradox_job(
                        company_name=company_name, base=base, listing=listing
                    )
                    if raw is not None:
                        result.jobs.append(raw)
                    continue
                details_fetched += 1
                detail_html = html
                detail_ld = extract_jobposting_ld(html)

            raw = normalize_paradox_job(
                company_name=company_name,
                base=base,
                listing=listing,
                detail_html=detail_html,
                detail_ld=detail_ld,
            )
            if raw is None:
                continue
            result.jobs.append(raw)

        result.timing["detail_s"] = round(time.monotonic() - detail_t0, 2)
        result.timing["total_s"] = round(
            float(result.timing.get("list_s") or 0) + float(result.timing.get("detail_s") or 0),
            2,
        )
        result.details_cached = details_cached
        result.details_fetched = details_fetched
        result.details_requested = details_requested
        if detail_failures and fetch_details:
            result.hydration_complete = False
        if fetch_details and details_requested and details_fetched < details_requested:
            result.hydration_complete = False

        logger.info(
            "paradox fetch company=%s host=%s listed=%s complete=%s "
            "cached=%s fetched=%s failures=%s",
            company_name,
            urlsplit(base).netloc,
            len(result.jobs),
            result.listing_complete,
            details_cached,
            details_fetched,
            detail_failures,
        )
        return result
