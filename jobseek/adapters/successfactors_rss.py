"""SuccessFactors public RSS job sitemap adapter (e.g. Scotiabank, Rogers).

Uses ``/sitemap.xml`` RSS feeds that anonymous visitors receive. Never requests
``/services/`` (disallowed by robots.txt). Stream-parses large feeds to keep
memory low. Rogers may include ``g:salary`` without currency/period — that
value is never published as salary unless the description states pay clearly.
"""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urlsplit

from jobseek.adapters.base import AdapterResult
from jobseek.adapters.sitemap_common import (
    PoliteClient,
    canada_in_text,
    description_plain,
    entry_cache_key,
)
from jobseek.filters.salary import (
    apply_salary_info_to_raw,
    currency_hint_from_location,
    extract_salary_from_text,
)
from jobseek.http_client import RateLimitedClient
from jobseek.models import RawJob

logger = logging.getLogger("jobseek.adapters.successfactors_rss")

_DEFAULT_BUDGET_S = 90.0


class SuccessFactorsRssAdapter:
    name = "successfactors_rss"

    def __init__(
        self,
        client: RateLimitedClient | None = None,
        *,
        min_interval_s: float = 2.0,
        list_budget_s: float | None = _DEFAULT_BUDGET_S,
        polite: PoliteClient | None = None,
    ) -> None:
        self.polite = polite or PoliteClient(client, min_interval_s=min_interval_s)
        self.list_budget_s = list_budget_s

    def fetch_company(self, company: dict[str, Any]) -> AdapterResult:
        company_name = str(company.get("name") or "").strip() or "Unknown"
        feed = (
            company.get("sitemap_url")
            or company.get("board_token")
            or company.get("careers_url")
            or ""
        ).strip()
        if feed and not feed.endswith(".xml"):
            # careers_url → host/sitemap.xml
            parts = urlsplit(feed if "://" in feed else "https://" + feed)
            feed = f"{parts.scheme}://{parts.netloc}/sitemap.xml"
        if not feed.startswith("http"):
            return AdapterResult(
                errors=[f"successfactors_rss: missing sitemap_url for {company_name}"]
            )

        result = AdapterResult(request_key=f"successfactors_rss:{urlsplit(feed).netloc}")
        t0 = time.monotonic()
        # robots first
        self.polite.fetch_robots(feed)
        if self.polite.stopped_reason:
            result.errors.append(
                f"successfactors_rss {company_name}: {self.polite.stopped_reason}"
            )
            result.listing_complete = False
            return result
        if not self.polite.allowed(feed):
            result.errors.append(
                f"successfactors_rss {company_name}: robots.txt disallows {feed}"
            )
            result.listing_complete = False
            return result

        require_ca = company.get("sf_require_canada")
        if require_ca is None:
            require_ca = True
        publish_feed_salary = bool(company.get("sf_publish_feed_salary"))

        chunks = self.polite.stream_bytes(
            feed, headers={"Accept": "application/xml,text/xml,*/*"}
        )
        if self.polite.stopped_reason:
            result.errors.append(
                f"successfactors_rss {company_name}: {self.polite.stopped_reason}"
            )
            result.listing_complete = False
            return result

        from jobseek.adapters.sitemap_common import iter_rss_items_from_chunks

        pages = 0
        seen: set[str] = set()
        try:
            for item in iter_rss_items_from_chunks(chunks or iter(())):
                pages = 1
                if (
                    self.list_budget_s is not None
                    and (time.monotonic() - t0) > self.list_budget_s
                ):
                    result.errors.append(
                        f"successfactors_rss {company_name}: list budget exceeded"
                    )
                    result.listing_complete = False
                    break
                location = item.location
                if require_ca and not canada_in_text(location, item.title):
                    continue
                desc = description_plain(item.description)
                # Salary: never trust bare g:salary without currency/period.
                salary_raw = smin = smax = scur = None
                if desc:
                    hint = currency_hint_from_location(location)
                    info = extract_salary_from_text(
                        desc, currency_hint=hint, location_hint=location
                    )
                    salary_raw, smin, smax, scur = apply_salary_info_to_raw(info=info)
                elif publish_feed_salary and item.salary_raw:
                    # Only if explicitly opted in (default off).
                    salary_raw = item.salary_raw

                job_id = item.job_id or item.guid or entry_cache_key(item.link)
                dedupe = str(job_id)
                if dedupe in seen:
                    continue
                seen.add(dedupe)
                apply_url = item.link.split("?")[0]
                result.jobs.append(
                    RawJob(
                        company=company_name,
                        title=item.title.strip(),
                        url=apply_url,
                        apply_url=apply_url,
                        source="successfactors_rss",
                        ats_provider="successfactors_rss",
                        ats_job_id=str(job_id),
                        location_raw=location,
                        description=desc or None,
                        salary_raw=salary_raw,
                        salary_min=smin,
                        salary_max=smax,
                        salary_currency=scur,
                        posted_date=None,
                        raw_payload={
                            "guid": item.guid,
                            "expiration": item.expiration,
                            "feed_salary_ignored": (
                                item.salary_raw if not publish_feed_salary else None
                            ),
                        },
                        description_complete=bool(desc),
                    )
                )
            else:
                result.listing_complete = True
        finally:
            result.list_pages = pages
            result.timing["list_s"] = round(time.monotonic() - t0, 2)
            if self.polite.stopped_reason and not result.listing_complete:
                result.errors.append(
                    f"successfactors_rss {company_name}: {self.polite.stopped_reason}"
                )

        logger.info(
            "sf_rss company=%s jobs=%s complete=%s",
            company_name,
            len(result.jobs),
            result.listing_complete,
        )
        return result
