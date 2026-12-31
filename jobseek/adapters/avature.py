"""Avature public careers SearchJobs HTML adapter (e.g. jobs.ea.com).

Uses the same anonymous SearchJobs listing the careers site serves to
browsers. Filter Canada at query time with ``search=Canada`` (or company
``avature_search``), then keep rows whose list location mentions Canada when
``avature_require_canada_location`` is true (default). On 429 or a bot
challenge the board stops for the run.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

from jobseek.adapters.base import AdapterResult, looks_like_bot_challenge
from jobseek.filters.salary import strip_html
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
    # List HTML has no description body — leave incomplete for enrich later.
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
        min_interval_s: float | None = None,
    ) -> None:
        self.client = client or RateLimitedClient(
            min_interval_s=min_interval_s if min_interval_s is not None else 0.75,
            max_retries=0,
        )
        self.page_size = max(1, min(int(page_size), _MAX_PAGE_SIZE))
        self.max_pages = max(1, int(max_pages))
        self.list_budget_s = list_budget_s

    def fetch_company(self, company: dict[str, Any]) -> AdapterResult:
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

        host = urlsplit(base).netloc
        result = AdapterResult(request_key=f"avature:{host}")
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
                try:
                    resp = self.client.get(url)
                except Exception as exc:  # noqa: BLE001
                    result.errors.append(f"avature {company_name}: {exc}")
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

        logger.info(
            "avature fetch company=%s host=%s jobs=%s complete=%s pages=%s",
            company_name,
            host,
            len(result.jobs),
            result.listing_complete,
            result.list_pages,
        )
        return result
