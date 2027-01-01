"""Avature public careers SearchJobs HTML adapter (e.g. jobs.ea.com).

Uses the same anonymous SearchJobs listing the careers site serves to
browsers. Filter Canada at query time with ``search=Canada`` (or company
``avature_search``), then keep rows whose list location mentions Canada when
``avature_require_canada_location`` is true (default). After listing, fetch
JobDetail pages for track-matched roles (bounded budget, URL cache) so export
``require_complete`` can publish them. On 429 or a bot challenge the board
stops for the run.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode, urlsplit

from jobseek.adapters.base import AdapterResult, looks_like_bot_challenge
from jobseek.adapters.sitemap_common import RobotsRules, description_plain
from jobseek.config_loader import load_search
from jobseek.filters.salary import (
    apply_salary_info_to_raw,
    currency_hint_from_location,
    extract_salary_from_text,
    strip_html,
)
from jobseek.filters.tracks import match_track
from jobseek.http_client import RateLimitedClient
from jobseek.models import RawJob

logger = logging.getLogger("jobseek.adapters.avature")

_ARTICLE = re.compile(
    r'<article\b[^>]*class="[^"]*\barticle--result\b[^"]*"[^>]*>(.*?)</article>',
    re.I | re.S,
)
_HREF_TITLE = re.compile(
    r'href="(https?://[^"]+/careers/JobDetail/[^"]+)"[^>]*>\s*([^<]+?)\s*</a>',
    re.I,
)
_LOCATION = re.compile(
    r'class="list-item-(?:location|\d+)"[^>]*>\s*([^<]+?)\s*<',
    re.I,
)
_ROLE_ID = re.compile(r"Role ID\s+(\d+)", re.I)
_TOTAL = re.compile(r"of\s+(\d+)", re.I)
_DETAIL_ARTICLE = re.compile(
    r"<article\b[^>]*>(.*?)</article>",
    re.I | re.S,
)
_AVATURE_MARKERS = (
    "avature",
    "avacdn.net",
    "list-item-location",
    "article--result",
    "JobDetail/",
)

_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 20  # Avature caps listing pages around 20 regardless of param
_DEFAULT_MAX_PAGES = 30
_DEFAULT_LIST_BUDGET_S = 55.0
_DEFAULT_DETAIL_BUDGET_S = 120.0
_DEFAULT_DETAIL_CAP = 80
_DEFAULT_SEARCH = "Canada"


def is_avature_html(html: str) -> bool:
    if not html:
        return False
    lower = html.casefold()
    return any(marker.casefold() in lower for marker in _AVATURE_MARKERS)


def parse_avature_base(company: dict[str, Any]) -> str | None:
    """Resolve SearchJobs base, e.g. https://jobs.ea.com/en_US/careers."""
    for key in ("avature_base_url", "careers_url", "board_token", "site_slug"):
        raw = (company.get(key) or "").strip()
        if not raw:
            continue
        if "://" not in raw:
            raw = "https://" + raw.lstrip("/")
        parts = urlsplit(raw)
        if not parts.netloc:
            continue
        path = parts.path or ""
        # Trim to .../careers when present; drop SearchJobs / JobDetail tails.
        lower = path.casefold()
        idx = lower.find("/careers")
        if idx >= 0:
            path = path[: idx + len("/careers")]
        elif not path or path == "/":
            path = "/careers"
        return f"{parts.scheme or 'https'}://{parts.netloc}{path.rstrip('/')}"
    return None


def build_search_url(
    base: str,
    *,
    job_offset: int,
    page_size: int,
    search: str | None,
) -> str:
    params: list[tuple[str, str]] = [
        ("jobRecordsPerPage", str(max(1, min(page_size, _MAX_PAGE_SIZE)))),
        ("jobOffset", str(max(0, job_offset))),
    ]
    if search:
        params.append(("search", search))
    return f"{base.rstrip('/')}/SearchJobs/?{urlencode(params)}"


def parse_total(html: str) -> int | None:
    match = _TOTAL.search(html or "")
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _location_is_canada(location: str | None) -> bool:
    if not location:
        return False
    return "canada" in location.casefold()


def parse_listing_articles(html: str) -> list[dict[str, str]]:
    """Extract title/url/location/id from SearchJobs result articles."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for art_match in _ARTICLE.finditer(html or ""):
        art = art_match.group(0)
        href_m = _HREF_TITLE.search(art)
        if not href_m:
            continue
        url = href_m.group(1).strip()
        title = strip_html(href_m.group(2)).strip()
        if not url or not title:
            continue
        loc_m = _LOCATION.search(art)
        location = strip_html(loc_m.group(1)).strip() if loc_m else ""
        role_m = _ROLE_ID.search(art)
        job_id = role_m.group(1) if role_m else ""
        if not job_id:
            tail = url.rstrip("/").split("/")[-1]
            if tail.isdigit():
                job_id = tail
        dedupe = job_id or url
        if dedupe in seen:
            continue
        seen.add(dedupe)
        out.append(
            {
                "title": title,
                "url": url,
                "location": location,
                "id": job_id,
            }
        )
    return out


def parse_avature_detail_description(html: str) -> str | None:
    """Pull the Description & Requirements article body from a JobDetail page."""
    best = ""
    for art_match in _DETAIL_ARTICLE.finditer(html or ""):
        art = art_match.group(1)
        heading_m = re.search(r"<h[123][^>]*>(.*?)</h[123]>", art, re.I | re.S)
        heading = strip_html(heading_m.group(1)).casefold() if heading_m else ""
        plain = description_plain(art)
        if not plain:
            continue
        if "description" in heading or "requirement" in heading:
            if len(plain) > len(best):
                best = plain
            continue
        # Fallback: keep the longest substantial article body.
        if len(plain) > len(best) and len(plain) >= 400:
            best = plain
    return best or None


def _cache_lookup(
    cache: dict[str, dict[str, Any]],
    *,
    url: str,
    job_id: str | None,
) -> dict[str, Any] | None:
    if not cache:
        return None
    entry = cache.get(url)
    if entry is None and job_id:
        entry = cache.get(str(job_id))
    if entry is None:
        path_id = url.rstrip("/").split("/")[-1].split("?")[0]
        entry = cache.get(path_id)
    if not entry:
        return None
    if not entry.get("description_complete"):
        return None
    if not (entry.get("description") or "").strip():
        return None
    return entry


def normalize_avature_job(
    *,
    company_name: str,
    listing: dict[str, str],
) -> RawJob | None:
    title = (listing.get("title") or "").strip()
    url = (listing.get("url") or "").strip()
    if not title or not url:
        return None
    location_raw = (listing.get("location") or "").strip() or None
    job_id = (listing.get("id") or "").strip() or None
    # List HTML has no description body — hydrate track-matched details below.
    return RawJob(
        company=company_name,
        title=title,
        url=url,
        apply_url=url,
        source="avature",
        ats_provider="avature",
        ats_job_id=job_id,
        location_raw=location_raw,
        description=None,
        salary_raw=None,
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        posted_date=None,
        raw_payload={"listing": listing},
        description_complete=False,
    )


class AvatureAdapter:
    """Reusable Avature SearchJobs HTML adapter."""

    name = "avature"

    def __init__(
        self,
        client: RateLimitedClient | None = None,
        *,
        page_size: int = _DEFAULT_PAGE_SIZE,
        max_pages: int = _DEFAULT_MAX_PAGES,
        list_budget_s: float | None = _DEFAULT_LIST_BUDGET_S,
        detail_budget_s: float | None = _DEFAULT_DETAIL_BUDGET_S,
        detail_fetch_cap: int = _DEFAULT_DETAIL_CAP,
        min_interval_s: float | None = None,
        description_cache: dict[str, dict[str, Any]] | None = None,
        search_cfg: dict[str, Any] | None = None,
        fetch_details: bool = True,
    ) -> None:
        self.client = client or RateLimitedClient(
            min_interval_s=min_interval_s if min_interval_s is not None else 0.75,
            max_retries=0,
        )
        self.page_size = max(1, min(int(page_size), _MAX_PAGE_SIZE))
        self.max_pages = max(1, int(max_pages))
        self.list_budget_s = list_budget_s
        self.detail_budget_s = detail_budget_s
        self.detail_fetch_cap = max(1, int(detail_fetch_cap))
        self._description_cache = dict(description_cache or {})
        self._search_cfg = search_cfg
        self.fetch_details = bool(fetch_details)
        self._stopped_reason: str | None = None

    def _get(self, url: str):
        try:
            return self.client.get(url)
        except Exception as exc:  # noqa: BLE001
            self._stopped_reason = str(exc)
            return None

    def _fetch_robots(self, origin: str) -> RobotsRules:
        robots_url = f"{origin.rstrip('/')}/robots.txt"
        resp = self._get(robots_url)
        if resp is None:
            rules = RobotsRules(raw="")
            rules.disallows.append("/")
            return rules
        if looks_like_bot_challenge(resp.status_code, resp.text or ""):
            self._stopped_reason = f"robots.txt HTTP {resp.status_code} (challenge)"
            rules = RobotsRules(raw="")
            rules.disallows.append("/")
            return rules
        if resp.status_code == 404:
            return RobotsRules(raw="")
        if resp.status_code != 200:
            self._stopped_reason = f"robots.txt HTTP {resp.status_code}"
            rules = RobotsRules(raw="")
            rules.disallows.append("/")
            return rules
        return RobotsRules.parse(resp.text or "")

    def _hydrate_details(
        self,
        result: AdapterResult,
        *,
        company_name: str,
        origin: str,
        local_cache: dict[str, dict[str, Any]],
        search_cfg: dict[str, Any],
        detail_cap: int,
    ) -> None:
        detail_t0 = time.monotonic()
        robots = self._fetch_robots(origin)
        if self._stopped_reason:
            result.errors.append(f"avature {company_name}: {self._stopped_reason}")
            result.hydration_complete = False
            return

        fetched = 0
        cached = 0
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for job in result.jobs:
            if not match_track(job.title, search_cfg).matched:
                continue
            cached_entry = _cache_lookup(
                local_cache, url=job.url, job_id=job.ats_job_id
            )
            if cached_entry:
                job.description = cached_entry.get("description")
                job.description_complete = True
                job.description_fetched_at = cached_entry.get(
                    "description_fetched_at"
                ) or now
                if cached_entry.get("salary_raw") and not job.salary_raw:
                    job.salary_raw = cached_entry.get("salary_raw")
                    job.salary_min = cached_entry.get("salary_min")
                    job.salary_max = cached_entry.get("salary_max")
                    job.salary_currency = cached_entry.get("salary_currency")
                cached += 1
                result.details_cached += 1
                continue

            if fetched >= detail_cap:
                result.errors.append(
                    f"avature {company_name}: detail fetch cap {detail_cap} reached"
                )
                break
            if (
                self.detail_budget_s is not None
                and (time.monotonic() - detail_t0) > self.detail_budget_s
            ):
                result.errors.append(
                    f"avature {company_name}: detail budget exceeded after {fetched} fetch(es)"
                )
                result.hydration_complete = False
                break
            if self._stopped_reason:
                result.errors.append(f"avature {company_name}: {self._stopped_reason}")
                result.hydration_complete = False
                break
            if not robots.allowed(job.url):
                logger.info("avature robots disallow %s", job.url)
                continue

            resp = self._get(job.url)
            fetched += 1
            result.details_requested += 1
            if resp is None:
                result.hydration_complete = False
                break
            html = resp.text or ""
            if looks_like_bot_challenge(resp.status_code, html):
                self._stopped_reason = (
                    f"HTTP {resp.status_code} challenge/rate-limit on JobDetail"
                )
                result.errors.append(f"avature {company_name}: {self._stopped_reason}")
                result.hydration_complete = False
                break
            if resp.status_code != 200:
                result.errors.append(
                    f"avature {company_name}: JobDetail HTTP {resp.status_code}"
                )
                result.hydration_complete = False
                continue

            desc = parse_avature_detail_description(html)
            if not desc:
                continue
            job.description = desc
            job.description_complete = True
            job.description_fetched_at = now
            hint = currency_hint_from_location(job.location_raw)
            salary_raw, smin, smax, scur = apply_salary_info_to_raw(
                info=extract_salary_from_text(
                    desc, currency_hint=hint, location_hint=job.location_raw
                )
            )
            job.salary_raw = salary_raw
            job.salary_min = smin
            job.salary_max = smax
            job.salary_currency = scur
            result.details_fetched += 1

        result.timing["detail_s"] = round(time.monotonic() - detail_t0, 2)
        result.timing["details_fetched"] = float(fetched)
        result.timing["details_cached"] = float(cached)
        if self._stopped_reason is None and result.hydration_complete is not False:
            result.hydration_complete = True

    def fetch_company(
        self,
        company: dict[str, Any],
        *,
        description_cache: dict[str, dict[str, Any]] | None = None,
    ) -> AdapterResult:
        base = parse_avature_base(company)
        company_name = str(company.get("name") or "").strip() or "Unknown"
        if not base:
            return AdapterResult(
                errors=[f"avature: missing careers_url/board_token for {company_name}"]
            )

        search = company.get("avature_search")
        if search is None:
            search = company.get("search", _DEFAULT_SEARCH)
        search_s = str(search).strip() if search else ""
        require_ca = company.get("avature_require_canada_location")
        if require_ca is None:
            require_ca = True
        else:
            require_ca = bool(require_ca)

        page_size = int(company.get("avature_page_size") or self.page_size)
        page_size = max(1, min(page_size, _MAX_PAGE_SIZE))
        max_pages = int(company.get("avature_max_pages") or self.max_pages)
        max_pages = max(1, max_pages)
        detail_cap = int(company.get("avature_detail_cap") or self.detail_fetch_cap)
        detail_cap = max(1, detail_cap)
        fetch_details = company.get("avature_fetch_details")
        if fetch_details is None:
            fetch_details = self.fetch_details
        else:
            fetch_details = bool(fetch_details)

        local_cache = (
            dict(description_cache)
            if description_cache is not None
            else dict(self._description_cache)
        )
        search_cfg = self._search_cfg or load_search()

        host = urlsplit(base).netloc
        parts = urlsplit(base)
        origin = f"{parts.scheme}://{parts.netloc}"
        result = AdapterResult(request_key=f"avature:{host}")
        self._stopped_reason = None
        list_t0 = time.monotonic()
        offset = 0
        total: int | None = None
        seen: set[str] = set()

        try:
            for page in range(1, max_pages + 1):
                if (
                    self.list_budget_s is not None
                    and (time.monotonic() - list_t0) > self.list_budget_s
                ):
                    result.errors.append(
                        f"avature {company_name}: list budget exceeded after {page - 1} page(s)"
                    )
                    result.listing_complete = False
                    break

                url = build_search_url(
                    base,
                    job_offset=offset,
                    page_size=page_size,
                    search=search_s or None,
                )
                resp = self._get(url)
                if resp is None:
                    result.errors.append(
                        f"avature {company_name}: {self._stopped_reason or 'request failed'}"
                    )
                    result.listing_complete = False
                    break

                result.raw_status = resp.status_code
                result.list_pages = page
                html = resp.text or ""
                if looks_like_bot_challenge(resp.status_code, html):
                    result.errors.append(
                        f"avature {company_name}: stopped on HTTP {resp.status_code} "
                        f"(rate limit or bot challenge) at offset {offset}"
                    )
                    result.listing_complete = False
                    break
                if resp.status_code != 200:
                    result.errors.append(
                        f"avature {company_name}: HTTP {resp.status_code} at offset {offset}"
                    )
                    result.listing_complete = False
                    break

                if page == 1 and total is None:
                    total = parse_total(html)
                listings = parse_listing_articles(html)
                if not listings:
                    result.listing_complete = True
                    break

                for listing in listings:
                    if require_ca and not _location_is_canada(listing.get("location")):
                        continue
                    raw = normalize_avature_job(
                        company_name=company_name, listing=listing
                    )
                    if raw is None:
                        continue
                    dedupe = raw.ats_job_id or raw.url
                    if dedupe in seen:
                        continue
                    seen.add(dedupe)
                    result.jobs.append(raw)

                offset += len(listings)
                if total is not None and offset >= total:
                    result.listing_complete = True
                    break
                if len(listings) < page_size:
                    result.listing_complete = True
                    break
            else:
                if total is not None and offset >= total:
                    result.listing_complete = True
                else:
                    result.listing_complete = False
                    result.errors.append(
                        f"avature {company_name}: hit max_pages={max_pages} "
                        f"with {len(result.jobs)}/{total if total is not None else '?'} jobs"
                    )
        finally:
            result.timing["list_s"] = round(time.monotonic() - list_t0, 2)
            if total is not None:
                result.timing["total"] = float(total)

        if fetch_details and result.jobs and self._stopped_reason is None:
            self._hydrate_details(
                result,
                company_name=company_name,
                origin=origin,
                local_cache=local_cache,
                search_cfg=search_cfg,
                detail_cap=detail_cap,
            )

        complete_n = sum(1 for j in result.jobs if j.description_complete)
        logger.info(
            "avature fetch company=%s host=%s jobs=%s complete_desc=%s "
            "listing_complete=%s pages=%s",
            company_name,
            host,
            len(result.jobs),
            complete_n,
            result.listing_complete,
            result.list_pages,
        )
        return result
