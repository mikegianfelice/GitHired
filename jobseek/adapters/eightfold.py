"""Eightfold public careers sitemap + JobPosting JSON-LD adapter.

Only ``/careers`` paths are allowed (robots.txt default Disallow: /). Never
calls Eightfold apply APIs. Selects Canadian URLs from the slug (contains
``canada``), pre-filters by track words in the slug, then fetches candidate
pages. Skips pages with no JobPosting or a robots noindex meta tag. Caps page
fetches (~100) and reuses cached descriptions when lastmod is unchanged.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import urlsplit

from jobseek.adapters.base import AdapterResult
from jobseek.adapters.sitemap_common import (
    PoliteClient,
    cache_fresh_entry,
    canada_in_url,
    canonical_job_url,
    description_plain,
    extract_json_ld_jobpostings,
    has_noindex,
    iter_sitemap_urls_from_chunks,
    locations_from_jobposting,
    slug_matches_tracks,
)
from jobseek.config_loader import load_search
from jobseek.filters.salary import (
    apply_salary_info_to_raw,
    currency_hint_from_location,
    extract_salary_from_text,
)
from jobseek.http_client import RateLimitedClient
from jobseek.models import RawJob

logger = logging.getLogger("jobseek.adapters.eightfold")

_DEFAULT_PAGE_CAP = 100
_DEFAULT_BUDGET_S = 240.0
_JOB_PATH = re.compile(r"/careers/job/", re.I)


class EightfoldAdapter:
    name = "eightfold"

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
        sitemap = (company.get("sitemap_url") or "").strip()
        if not sitemap:
            token = (company.get("board_token") or "").strip()
            careers = (company.get("careers_url") or "").strip()
            if token.startswith("http"):
                sitemap = token
            elif careers:
                parts = urlsplit(careers if "://" in careers else "https://" + careers)
                domain = company.get("eightfold_domain") or parts.netloc.replace(
                    "apply.", ""
                ).replace("careers.", "")
                # Prefer explicit careers host + /careers/sitemap.xml?domain=
                host = parts.netloc
                domain_q = company.get("eightfold_domain")
                if not domain_q and "microsoft" in host:
                    domain_q = "microsoft.com"
                if not domain_q and "qualcomm" in host:
                    domain_q = "qualcomm.com"
                sitemap = (
                    f"{parts.scheme}://{host}/careers/sitemap.xml"
                    + (f"?domain={domain_q}" if domain_q else "")
                )
        if not sitemap.startswith("http"):
            return AdapterResult(
                errors=[f"eightfold: missing sitemap_url for {company_name}"]
            )

        local_cache = (
            dict(description_cache)
            if description_cache is not None
            else dict(self._description_cache)
        )
        search_cfg = self._search_cfg or load_search()
        page_cap = int(company.get("eightfold_page_cap") or self.page_fetch_cap)
        page_cap = max(1, page_cap)

        result = AdapterResult(
            request_key=f"eightfold:{urlsplit(sitemap).netloc}"
        )
        t0 = time.monotonic()
        self.polite.fetch_robots(sitemap)
        if self.polite.stopped_reason:
            result.errors.append(f"eightfold {company_name}: {self.polite.stopped_reason}")
            result.listing_complete = False
            return result

        chunks = self.polite.stream_bytes(
            sitemap, headers={"Accept": "application/xml,text/xml,*/*"}
        )
        if self.polite.stopped_reason:
            result.errors.append(f"eightfold {company_name}: {self.polite.stopped_reason}")
            result.listing_complete = False
            return result

        candidates: list[tuple[str, str | None]] = []
        for entry in iter_sitemap_urls_from_chunks(chunks or iter(())):
            if not _JOB_PATH.search(entry.loc):
                continue
            if not canada_in_url(entry.loc):
                continue
            if not slug_matches_tracks(entry.loc, search_cfg):
                continue
            candidates.append((entry.loc, entry.lastmod))

        result.list_pages = 1
        result.timing["candidates"] = float(len(candidates))
        fetched = 0
        cached = 0
        skipped_noindex = 0

        for url, lastmod in candidates:
            if fetched >= page_cap:
                result.errors.append(
                    f"eightfold {company_name}: page fetch cap {page_cap} reached"
                )
                break
            if (
                self.list_budget_s is not None
                and (time.monotonic() - t0) > self.list_budget_s
            ):
                result.errors.append(
                    f"eightfold {company_name}: budget exceeded after {fetched} fetches"
                )
                result.listing_complete = False
                break
            if self.polite.stopped_reason:
                result.errors.append(
                    f"eightfold {company_name}: {self.polite.stopped_reason}"
                )
                result.listing_complete = False
                break

            cached_entry = cache_fresh_entry(
                local_cache, url=url, lastmod=lastmod
            )
            if cached_entry:
                cached += 1
                result.jobs.append(
                    RawJob(
                        company=company_name,
                        title=str(cached_entry.get("title") or "Cached role"),
                        url=canonical_job_url(url),
                        apply_url=canonical_job_url(url),
                        source="eightfold",
                        ats_provider="eightfold",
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
                result.errors.append(
                    f"eightfold {company_name}: HTTP {resp.status_code} for job page"
                )
                result.hydration_complete = False
                continue
            html = resp.text or ""
            if has_noindex(html):
                skipped_noindex += 1
                continue
            postings = extract_json_ld_jobpostings(html)
            if not postings:
                continue
            jp = postings[0]
            title = (jp.get("title") or "").strip()
            if not title:
                continue
            location_raw, has_canada = locations_from_jobposting(jp)
            if not has_canada and not canada_in_url(url):
                continue
            desc = description_plain(jp.get("description") if isinstance(jp.get("description"), str) else "")
            hint = currency_hint_from_location(location_raw)
            salary_raw, smin, smax, scur = apply_salary_info_to_raw(
                info=extract_salary_from_text(
                    desc, currency_hint=hint, location_hint=location_raw
                )
            )
            job_id_m = re.search(r"/careers/job/(\d+)", url)
            job_id = job_id_m.group(1) if job_id_m else None
            apply_url = canonical_job_url(jp.get("url") if isinstance(jp.get("url"), str) else url)
            result.details_fetched += 1
            result.jobs.append(
                RawJob(
                    company=company_name,
                    title=title,
                    url=apply_url,
                    apply_url=apply_url,
                    source="eightfold",
                    ats_provider="eightfold",
                    ats_job_id=job_id,
                    location_raw=location_raw,
                    description=desc or None,
                    salary_raw=salary_raw,
                    salary_min=smin,
                    salary_max=smax,
                    salary_currency=scur,
                    posted_date=(
                        str(jp.get("datePosted"))[:10]
                        if isinstance(jp.get("datePosted"), str)
                        else None
                    ),
                    raw_payload={"lastmod": lastmod},
                    description_complete=bool(desc),
                )
            )

        result.details_cached = cached
        result.timing["list_s"] = round(time.monotonic() - t0, 2)
        result.timing["fetched"] = float(fetched)
        result.timing["skipped_noindex"] = float(skipped_noindex)
        if not self.polite.stopped_reason and fetched <= page_cap:
            # Complete when we walked candidates (even if noindex skipped all).
            result.listing_complete = True
        logger.info(
            "eightfold company=%s candidates=%s jobs=%s noindex_skips=%s fetched=%s",
            company_name,
            len(candidates),
            len(result.jobs),
            skipped_noindex,
            fetched,
        )
        return result
