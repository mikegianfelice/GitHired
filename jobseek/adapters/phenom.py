"""Phenom public sitemap + JobPosting JSON-LD adapter.

Uses employer sitemap.xml under allowed careers paths. Pre-filters by title
words in the URL slug against GitHired tracks, then fetches candidate job
pages. Confirms Canada from JSON-LD (falls back to embedded Phenom page data).
Never requests apply / tracking / chatbot paths disallowed by robots.txt.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import unquote, urlsplit

from jobseek.adapters.base import AdapterResult
from jobseek.adapters.sitemap_common import (
    PoliteClient,
    cache_fresh_entry,
    canada_in_text,
    canonical_job_url,
    description_plain,
    extract_json_ld_jobpostings,
    has_noindex,
    iter_sitemap_urls_from_chunks,
    locations_from_jobposting,
    slug_matches_tracks,
    slug_title_from_url,
)
from jobseek.config_loader import load_search
from jobseek.filters.salary import (
    apply_salary_info_to_raw,
    currency_hint_from_location,
    extract_salary_from_text,
)
from jobseek.http_client import RateLimitedClient
from jobseek.models import RawJob

logger = logging.getLogger("jobseek.adapters.phenom")

_DEFAULT_PAGE_CAP = 100
_DEFAULT_BUDGET_S = 240.0
_JOB_PATH = re.compile(r"/job/", re.I)
_PHENOM_COUNTRY = re.compile(
    r'"(?:countryCode|addressCountry|country)"\s*:\s*"?(CAN|CA|Canada)"?',
    re.I,
)


def phenom_embedded_canada(html: str) -> tuple[str | None, bool]:
    """Fallback location when JSON-LD is missing — read public Phenom bootstrap JSON."""
    has_ca = bool(_PHENOM_COUNTRY.search(html or ""))
    loc = None
    # Common Phenom jobDetail location fields in phApp.ddo
    m = re.search(
        r'"jobDetail"\s*:\s*(\{.*?\})\s*,\s*"',
        html or "",
        re.S,
    )
    if m:
        blob = m.group(1)
        # Prefer city/state/country fragments without full JSON parse when huge.
        city = re.search(r'"city"\s*:\s*"([^"]+)"', blob)
        region = re.search(r'"(?:state|stateName|region)"\s*:\s*"([^"]+)"', blob)
        country = re.search(
            r'"(?:country|countryCode|countryName)"\s*:\s*"([^"]+)"', blob
        )
        parts = [
            city.group(1) if city else "",
            region.group(1) if region else "",
            country.group(1) if country else "",
        ]
        text = ", ".join(p for p in parts if p)
        if text:
            loc = text
            if country and country.group(1).upper() in {"CA", "CAN", "CANADA"}:
                has_ca = True
    if not has_ca:
        has_ca = canada_in_text(loc, html[:2000] if html else "")
    return loc, has_ca


class PhenomAdapter:
    name = "phenom"

    def __init__(
        self,
        client: RateLimitedClient | None = None,
        *,
        min_interval_s: float = 2.0,
        page_fetch_cap: int = _DEFAULT_PAGE_CAP,
        list_budget_s: float | None = _DEFAULT_BUDGET_S,
        polite: PoliteClient | None = None,
        description_cache: dict[str, dict[str, Any]] | None = None,
        search_cfg: dict[str, Any] | None = None,
    ) -> None:
        self.polite = polite or PoliteClient(client, min_interval_s=min_interval_s)
        self.page_fetch_cap = max(1, int(page_fetch_cap))
        self.list_budget_s = list_budget_s
        self._description_cache = dict(description_cache or {})
        self._search_cfg = search_cfg

    def fetch_company(
        self,
        company: dict[str, Any],
        *,
        description_cache: dict[str, dict[str, Any]] | None = None,
    ) -> AdapterResult:
        company_name = str(company.get("name") or "").strip() or "Unknown"
        sitemap = (company.get("sitemap_url") or company.get("board_token") or "").strip()
        if not sitemap.startswith("http"):
            careers = (company.get("careers_url") or "").strip()
            if careers:
                parts = urlsplit(careers if "://" in careers else "https://" + careers)
                # Prefer locale path from careers_url when present.
                path = parts.path.rstrip("/") or ""
                if not path.endswith("sitemap.xml"):
                    # e.g. /ca/en or /us/en
                    locale = path if path else "/ca/en"
                    sitemap = f"{parts.scheme}://{parts.netloc}{locale}/sitemap.xml"
                else:
                    sitemap = f"{parts.scheme}://{parts.netloc}{path}"
        if not sitemap.startswith("http"):
            return AdapterResult(errors=[f"phenom: missing sitemap_url for {company_name}"])

        local_cache = (
            dict(description_cache)
            if description_cache is not None
            else dict(self._description_cache)
        )
        search_cfg = self._search_cfg or load_search()
        page_cap = int(company.get("phenom_page_cap") or self.page_fetch_cap)
        require_ca = company.get("phenom_require_canada")
        if require_ca is None:
            require_ca = True

        result = AdapterResult(request_key=f"phenom:{urlsplit(sitemap).netloc}")
        t0 = time.monotonic()
        self.polite.fetch_robots(sitemap)
        if self.polite.stopped_reason:
            result.errors.append(f"phenom {company_name}: {self.polite.stopped_reason}")
            result.listing_complete = False
            return result

        chunks = self.polite.stream_bytes(
            sitemap, headers={"Accept": "application/xml,text/xml,*/*"}
        )
        if self.polite.stopped_reason:
            result.errors.append(f"phenom {company_name}: {self.polite.stopped_reason}")
            result.listing_complete = False
            return result

        candidates: list[tuple[str, str | None]] = []
        for entry in iter_sitemap_urls_from_chunks(chunks or iter(())):
            if not _JOB_PATH.search(entry.loc):
                continue
            # Avoid apply/tracking paths even if linked.
            path_l = urlsplit(entry.loc).path.casefold()
            if any(
                x in path_l
                for x in ("/apply", "chatbot", "phenomtrack", "jobcart", "talentcommunity")
            ):
                continue
            if not slug_matches_tracks(entry.loc, search_cfg):
                # Phenom slugs are Title-Case path segments — also try unquote title.
                guess = unquote(entry.loc.rstrip("/").split("/")[-1]).replace("-", " ")
                from jobseek.filters.tracks import match_track

                if not match_track(guess, search_cfg).matched:
                    continue
            candidates.append((entry.loc, entry.lastmod))

        result.list_pages = 1
        fetched = 0
        cached = 0
        for url, lastmod in candidates:
            if fetched >= page_cap:
                result.errors.append(
                    f"phenom {company_name}: page fetch cap {page_cap} reached"
                )
                break
            if (
                self.list_budget_s is not None
                and (time.monotonic() - t0) > self.list_budget_s
            ):
                result.errors.append(f"phenom {company_name}: budget exceeded")
                result.listing_complete = False
                break
            if self.polite.stopped_reason:
                result.errors.append(
                    f"phenom {company_name}: {self.polite.stopped_reason}"
                )
                result.listing_complete = False
                break

            cached_entry = cache_fresh_entry(local_cache, url=url, lastmod=lastmod)
            if cached_entry and (cached_entry.get("title") or cached_entry.get("description")):
                cached += 1
                result.jobs.append(
                    RawJob(
                        company=company_name,
                        title=str(cached_entry.get("title") or slug_title_from_url(url)),
                        url=canonical_job_url(url),
                        apply_url=canonical_job_url(url),
                        source="phenom",
                        ats_provider="phenom",
                        ats_job_id=str(cached_entry.get("ats_job_id") or "") or None,
                        location_raw=cached_entry.get("location_raw"),
                        description=cached_entry.get("description"),
                        description_complete=True,
                        description_fetched_at=cached_entry.get(
                            "description_fetched_at"
                        ),
                        raw_payload={"lastmod": lastmod, "cache": True},
                    )
                )
                continue

            resp = self.polite.get(url, headers={"Accept": "text/html"})
            fetched += 1
            result.details_requested += 1
            if resp is None:
                result.listing_complete = False
                break
            result.raw_status = resp.status_code
            if resp.status_code != 200:
                result.hydration_complete = False
                continue
            html = resp.text or ""
            if has_noindex(html) and not extract_json_ld_jobpostings(html):
                continue
            postings = extract_json_ld_jobpostings(html)
            location_raw = None
            has_canada = False
            title = ""
            desc = ""
            posted = None
            if postings:
                jp = postings[0]
                title = (jp.get("title") or "").strip()
                location_raw, has_canada = locations_from_jobposting(jp)
                if isinstance(jp.get("description"), str):
                    desc = description_plain(jp["description"])
                if isinstance(jp.get("datePosted"), str):
                    posted = jp["datePosted"][:10]
            if not title or not has_canada:
                emb_loc, emb_ca = phenom_embedded_canada(html)
                has_canada = has_canada or emb_ca
                location_raw = location_raw or emb_loc
                if not title:
                    title = slug_title_from_url(url).replace("-", " ")
                    # Prefer visible h1
                    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.I | re.S)
                    if h1:
                        title = description_plain(h1.group(1)) or title
            if require_ca and not has_canada:
                continue
            if not title:
                continue
            if not desc:
                # Try job description container
                m = re.search(
                    r'class="[^"]*job-description[^"]*"[^>]*>(.*?)</div>',
                    html,
                    re.I | re.S,
                )
                if m:
                    desc = description_plain(m.group(1))
            hint = currency_hint_from_location(location_raw)
            salary_raw, smin, smax, scur = apply_salary_info_to_raw(
                info=extract_salary_from_text(
                    desc, currency_hint=hint, location_hint=location_raw
                )
            )
            job_id_m = re.search(r"/job/([^/]+)/", url)
            job_id = job_id_m.group(1) if job_id_m else url.rstrip("/").split("/")[-1]
            result.details_fetched += 1
            result.jobs.append(
                RawJob(
                    company=company_name,
                    title=title,
                    url=canonical_job_url(url),
                    apply_url=canonical_job_url(url),
                    source="phenom",
                    ats_provider="phenom",
                    ats_job_id=str(job_id),
                    location_raw=location_raw,
                    description=desc or None,
                    salary_raw=salary_raw,
                    salary_min=smin,
                    salary_max=smax,
                    salary_currency=scur,
                    posted_date=posted,
                    raw_payload={"lastmod": lastmod},
                    description_complete=bool(desc),
                )
            )

        result.details_cached = cached
        result.timing["list_s"] = round(time.monotonic() - t0, 2)
        result.timing["fetched"] = float(fetched)
        if not self.polite.stopped_reason:
            result.listing_complete = True
        logger.info(
            "phenom company=%s candidates=%s jobs=%s fetched=%s",
            company_name,
            len(candidates),
            len(result.jobs),
            fetched,
        )
        return result
