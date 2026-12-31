"""SuccessFactors HTML sitemap + JobPosting microdata adapter (TELUS, Canada Life).

Job URLs in ``/sitemap.xml`` often encode city/province. Detail pages expose
schema.org JobPosting microdata. Never uses ``/services/`` or
``/talentcommunity/`` paths. Optional ``dedupe_against_companies`` skips titles
already present for sibling boards (e.g. TELUS vs TELUS Health Workday).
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
    canada_in_url,
    canonical_job_url,
    description_plain,
    extract_microdata_jobposting,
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

logger = logging.getLogger("jobseek.adapters.successfactors_html")

_DEFAULT_PAGE_CAP = 100
_DEFAULT_BUDGET_S = 240.0
_JOB_PATH = re.compile(r"/job/", re.I)


class SuccessFactorsHtmlAdapter:
    name = "successfactors_html"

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
        known_titles: set[str] | None = None,
    ) -> None:
        self.polite = polite or PoliteClient(client, min_interval_s=min_interval_s)
        self.page_fetch_cap = max(1, int(page_fetch_cap))
        self.list_budget_s = list_budget_s
        self._description_cache = dict(description_cache or {})
        self._search_cfg = search_cfg
        self._known_titles = {t.casefold() for t in (known_titles or set())}

    def fetch_company(
        self,
        company: dict[str, Any],
        *,
        description_cache: dict[str, dict[str, Any]] | None = None,
        known_titles: set[str] | None = None,
    ) -> AdapterResult:
        company_name = str(company.get("name") or "").strip() or "Unknown"
        sitemap = (company.get("sitemap_url") or company.get("board_token") or "").strip()
        if not sitemap.startswith("http"):
            careers = (company.get("careers_url") or "").strip()
            if careers:
                parts = urlsplit(careers if "://" in careers else "https://" + careers)
                sitemap = f"{parts.scheme}://{parts.netloc}/sitemap.xml"
        if not sitemap.startswith("http"):
            return AdapterResult(
                errors=[f"successfactors_html: missing sitemap_url for {company_name}"]
            )

        local_cache = (
            dict(description_cache)
            if description_cache is not None
            else dict(self._description_cache)
        )
        search_cfg = self._search_cfg or load_search()
        page_cap = int(company.get("sf_page_cap") or self.page_fetch_cap)
        prefilter = company.get("sf_prefilter_tracks")
        if prefilter is None:
            prefilter = True
        known = set(self._known_titles)
        if known_titles:
            known |= {t.casefold() for t in known_titles}

        result = AdapterResult(
            request_key=f"successfactors_html:{urlsplit(sitemap).netloc}"
        )
        t0 = time.monotonic()
        self.polite.fetch_robots(sitemap)
        if self.polite.stopped_reason:
            result.errors.append(
                f"successfactors_html {company_name}: {self.polite.stopped_reason}"
            )
            result.listing_complete = False
            return result

        chunks = self.polite.stream_bytes(
            sitemap, headers={"Accept": "application/xml,text/xml,*/*"}
        )
        if self.polite.stopped_reason:
            result.errors.append(
                f"successfactors_html {company_name}: {self.polite.stopped_reason}"
            )
            result.listing_complete = False
            return result

        candidates: list[tuple[str, str | None]] = []
        for entry in iter_sitemap_urls_from_chunks(chunks or iter(())):
            if not _JOB_PATH.search(entry.loc):
                continue
            path_l = urlsplit(entry.loc).path.casefold()
            if any(
                x in path_l
                for x in ("/talentcommunity/", "/services/", "/applybutton/", "/preapply/")
            ):
                continue
            # URL often encodes Canadian city/province — keep CA hints.
            if not (
                canada_in_url(entry.loc)
                or canada_in_text(unquote(entry.loc))
                or re.search(r"-(ON|QC|BC|AB|MB|SK|NS|NB|NL|PE|YT|NT|NU)(/|$)", entry.loc)
            ):
                # Still allow; confirm on page. Prefer CA URL signals when present.
                pass
            if prefilter and not slug_matches_tracks(entry.loc, search_cfg):
                guess = slug_title_from_url(entry.loc)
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
                    f"successfactors_html {company_name}: page fetch cap {page_cap}"
                )
                break
            if (
                self.list_budget_s is not None
                and (time.monotonic() - t0) > self.list_budget_s
            ):
                result.errors.append(
                    f"successfactors_html {company_name}: budget exceeded"
                )
                result.listing_complete = False
                break
            if self.polite.stopped_reason:
                result.errors.append(
                    f"successfactors_html {company_name}: {self.polite.stopped_reason}"
                )
                result.listing_complete = False
                break

            cached_entry = cache_fresh_entry(local_cache, url=url, lastmod=lastmod)
            if cached_entry and cached_entry.get("description_complete"):
                title = str(cached_entry.get("title") or "")
                if title and title.casefold() in known:
                    continue
                cached += 1
                result.jobs.append(
                    RawJob(
                        company=company_name,
                        title=title or slug_title_from_url(url),
                        url=canonical_job_url(url),
                        apply_url=canonical_job_url(url),
                        source="successfactors_html",
                        ats_provider="successfactors_html",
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
            if has_noindex(html) and "JobPosting" not in html:
                continue
            jp = extract_microdata_jobposting(html)
            if not jp:
                continue
            title = (jp.get("title") or "").strip()
            if not title:
                continue
            if title.casefold() in known:
                continue
            location_raw, has_canada = locations_from_jobposting(jp)
            if not has_canada and not canada_in_text(location_raw, unquote(url)):
                # TELUS/Canada Life boards are Canada-primary; keep when URL has province.
                if not re.search(
                    r"-(ON|QC|BC|AB|MB|SK|NS|NB|NL|PE|YT|NT|NU)(/|$)", url
                ):
                    continue
                has_canada = True
            desc = description_plain(
                jp.get("description") if isinstance(jp.get("description"), str) else ""
            )
            if not desc:
                m = re.search(
                    r'data-careersite-propertyid="description"[^>]*>([\s\S]*?)</span>',
                    html,
                    re.I,
                )
                if m:
                    desc = description_plain(m.group(1))
            hint = currency_hint_from_location(location_raw)
            salary_raw, smin, smax, scur = apply_salary_info_to_raw(
                info=extract_salary_from_text(
                    desc, currency_hint=hint, location_hint=location_raw
                )
            )
            job_id = url.rstrip("/").split("/")[-1]
            result.details_fetched += 1
            result.jobs.append(
                RawJob(
                    company=company_name,
                    title=title,
                    url=canonical_job_url(url),
                    apply_url=canonical_job_url(url),
                    source="successfactors_html",
                    ats_provider="successfactors_html",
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
                        and re.match(r"\d{4}-\d{2}-\d{2}", str(jp.get("datePosted")))
                        else None
                    ),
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
            "sf_html company=%s candidates=%s jobs=%s fetched=%s",
            company_name,
            len(candidates),
            len(result.jobs),
            fetched,
        )
        return result
