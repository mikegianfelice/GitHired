"""Amazon.jobs public search.json adapter (Canada filter at query time).

Anonymous visitors get ``/en/search.json`` with ``country=CAN`` (ISO-3166-1
alpha-3). robots.txt allows ``/en/search.json`` (only ``/internal`` is
disallowed for ``User-agent: *``). On 429 or a bot challenge the board stops
for the run — no CAPTCHA solving or challenge bypass.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any
from urllib.parse import urlencode

from jobseek.adapters.base import AdapterResult, looks_like_bot_challenge
from jobseek.filters.salary import (
    apply_salary_info_to_raw,
    currency_hint_from_location,
    extract_salary_from_text,
    strip_html,
)
from jobseek.http_client import RateLimitedClient
from jobseek.models import RawJob

logger = logging.getLogger("jobseek.adapters.amazon")

_SEARCH_URL = "https://www.amazon.jobs/en/search.json"
_DEFAULT_COUNTRY = "CAN"
_DEFAULT_PAGE_SIZE = 100
_MAX_PAGE_SIZE = 100
_DEFAULT_MAX_PAGES = 20
_DEFAULT_LIST_BUDGET_S = 55.0


def _parse_location_blob(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip().startswith("{"):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return payload if isinstance(payload, dict) else None
    return None


def location_from_job(item: dict[str, Any]) -> str | None:
    """Build a location string from amazon.jobs list fields (never invent cities)."""
    locs = item.get("locations")
    if isinstance(locs, list):
        formatted: list[str] = []
        arrangement: str | None = None
        for entry in locs:
            blob = _parse_location_blob(entry)
            if not blob:
                if isinstance(entry, str) and entry.strip():
                    formatted.append(entry.strip())
                continue
            parts = [
                (blob.get("normalizedCityName") or blob.get("city") or "").strip(),
                (blob.get("normalizedStateName") or blob.get("region") or "").strip(),
                (
                    blob.get("normalizedCountryName")
                    or blob.get("normalizedCountryCode")
                    or blob.get("countryIso3a")
                    or ""
                ).strip(),
            ]
            text = ", ".join(p for p in parts if p)
            if text and text not in formatted:
                formatted.append(text)
            loc_type = str(blob.get("type") or "").strip().upper()
            if loc_type in {"REMOTE", "VIRTUAL"}:
                arrangement = "Remote"
            elif loc_type == "HYBRID" and arrangement != "Remote":
                arrangement = "Hybrid"
        if formatted:
            out = "; ".join(formatted)
            if arrangement and arrangement.casefold() not in out.casefold():
                out = f"{out} ({arrangement})"
            return out

    for key in ("normalized_location", "location"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    parts = [
        (item.get("city") or "").strip(),
        (item.get("state") or "").strip(),
        (item.get("country_code") or "").strip(),
    ]
    text = ", ".join(p for p in parts if p)
    return text or None


def job_url(item: dict[str, Any]) -> str | None:
    path = (item.get("job_path") or "").strip()
    if path.startswith("http"):
        return path.split("?")[0]
    if path.startswith("/"):
        return f"https://www.amazon.jobs{path.split('?')[0]}"
    absolute = (item.get("url") or "").strip()
    if absolute.startswith("http"):
        return absolute.split("?")[0]
    return None


def description_from_job(item: dict[str, Any]) -> str:
    chunks: list[str] = []
    for key in (
        "description",
        "basic_qualifications",
        "preferred_qualifications",
        "description_short",
    ):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            chunks.append(val.strip())
    if not chunks:
        return ""
    return strip_html("\n\n".join(chunks)).strip()


def build_search_url(
    *,
    offset: int,
    result_limit: int,
    country: str,
    base_query: str = "",
) -> str:
    params = {
        "offset": max(0, int(offset)),
        "result_limit": max(1, min(int(result_limit), _MAX_PAGE_SIZE)),
        "sort": "relevant",
        "country": country.strip() or _DEFAULT_COUNTRY,
        "base_query": base_query or "",
        "city": "",
        "region": "",
        "county": "",
    }
    return f"{_SEARCH_URL}?{urlencode(params)}"


def normalize_amazon_job(
    *,
    company_name: str,
    item: dict[str, Any],
) -> RawJob | None:
    title = (item.get("title") or "").strip()
    url = job_url(item)
    job_id = str(item.get("id") or item.get("id_icims") or "").strip()
    if not title or not url:
        return None

    location_raw = location_from_job(item)
    description = description_from_job(item)
    hint = currency_hint_from_location(location_raw)
    salary_raw, smin, smax, scur = apply_salary_info_to_raw(
        info=extract_salary_from_text(
            description, currency_hint=hint, location_hint=location_raw
        )
    )
    posted = item.get("posted_date")
    posted_s = str(posted).strip() if posted else None

    employer = (item.get("company_name") or "").strip() or company_name
    return RawJob(
        company=employer,
        title=title,
        url=url,
        apply_url=url,
        source="amazon",
        ats_provider="amazon",
        ats_job_id=job_id or None,
        location_raw=location_raw,
        description=description or None,
        salary_raw=salary_raw,
        salary_min=smin,
        salary_max=smax,
        salary_currency=scur,
        posted_date=posted_s,
        raw_payload={
            "id": item.get("id"),
            "id_icims": item.get("id_icims"),
            "job_path": item.get("job_path"),
            "job_category": item.get("job_category"),
            "country_code": item.get("country_code"),
            "normalized_location": item.get("normalized_location"),
        },
        description_complete=bool(description),
    )


class AmazonAdapter:
    """Public amazon.jobs search.json adapter (Canada via ``country=CAN``)."""

    name = "amazon"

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
            min_interval_s=min_interval_s if min_interval_s is not None else 0.5,
            max_retries=0,
        )
        self.page_size = max(1, min(int(page_size), _MAX_PAGE_SIZE))
        self.max_pages = max(1, int(max_pages))
        self.list_budget_s = list_budget_s

    def fetch_company(self, company: dict[str, Any]) -> AdapterResult:
        token = (company.get("board_token") or company.get("site_slug") or "amazon").strip()
        company_name = str(company.get("name") or "Amazon").strip() or "Amazon"
        country = (
            company.get("amazon_country")
            or company.get("country")
            or _DEFAULT_COUNTRY
        )
        country = str(country).strip().upper() or _DEFAULT_COUNTRY
        base_query = str(company.get("amazon_query") or company.get("query") or "").strip()
        page_size = int(company.get("amazon_page_size") or self.page_size)
        page_size = max(1, min(page_size, _MAX_PAGE_SIZE))
        max_pages = int(company.get("amazon_max_pages") or self.max_pages)
        max_pages = max(1, max_pages)

        result = AdapterResult(request_key=f"amazon:{token}:{country}")
        list_t0 = time.monotonic()
        offset = 0
        hits: int | None = None
        seen_ids: set[str] = set()

        try:
            for page in range(1, max_pages + 1):
                if (
                    self.list_budget_s is not None
                    and (time.monotonic() - list_t0) > self.list_budget_s
                ):
                    result.errors.append(
                        f"amazon {company_name}: list budget exceeded after {page - 1} page(s)"
                    )
                    result.listing_complete = False
                    break

                url = build_search_url(
                    offset=offset,
                    result_limit=page_size,
                    country=country,
                    base_query=base_query,
                )
                try:
                    resp = self.client.get(url)
                except Exception as exc:  # noqa: BLE001
                    result.errors.append(f"amazon {company_name}: {exc}")
                    result.listing_complete = False
                    break

                result.raw_status = resp.status_code
                result.list_pages = page
                body = resp.text or ""
                if looks_like_bot_challenge(resp.status_code, body):
                    result.errors.append(
                        f"amazon {company_name}: stopped on HTTP {resp.status_code} "
                        f"(rate limit or bot challenge) at offset {offset}"
                    )
                    result.listing_complete = False
                    break
                if resp.status_code != 200:
                    result.errors.append(
                        f"amazon {company_name}: HTTP {resp.status_code} at offset {offset}"
                    )
                    result.listing_complete = False
                    break

                try:
                    payload = resp.json()
                except Exception as exc:  # noqa: BLE001
                    result.errors.append(
                        f"amazon {company_name}: invalid JSON ({exc})"
                    )
                    result.listing_complete = False
                    break
                if not isinstance(payload, dict):
                    result.errors.append(
                        f"amazon {company_name}: unexpected payload type"
                    )
                    result.listing_complete = False
                    break
                if payload.get("error"):
                    result.errors.append(
                        f"amazon {company_name}: API error {payload.get('error')!r}"
                    )
                    result.listing_complete = False
                    break

                try:
                    hits = int(payload.get("hits")) if payload.get("hits") is not None else hits
                except (TypeError, ValueError):
                    pass

                jobs = payload.get("jobs") or []
                if not isinstance(jobs, list):
                    result.errors.append(f"amazon {company_name}: jobs not a list")
                    result.listing_complete = False
                    break
                if not jobs:
                    result.listing_complete = True
                    break

                for item in jobs:
                    if not isinstance(item, dict):
                        continue
                    raw = normalize_amazon_job(company_name=company_name, item=item)
                    if raw is None:
                        continue
                    dedupe = raw.ats_job_id or raw.url
                    if dedupe in seen_ids:
                        continue
                    seen_ids.add(dedupe)
                    result.jobs.append(raw)

                offset += len(jobs)
                if hits is not None and offset >= hits:
                    result.listing_complete = True
                    break
                if len(jobs) < page_size:
                    result.listing_complete = True
                    break
            else:
                if hits is not None and offset >= hits:
                    result.listing_complete = True
                else:
                    result.listing_complete = False
                    result.errors.append(
                        f"amazon {company_name}: hit max_pages={max_pages} "
                        f"with {len(result.jobs)}/{hits if hits is not None else '?'} jobs"
                    )
        finally:
            result.timing["list_s"] = round(time.monotonic() - list_t0, 2)
            if hits is not None:
                result.timing["hits"] = float(hits)

        logger.info(
            "amazon fetch company=%s country=%s jobs=%s complete=%s pages=%s",
            company_name,
            country,
            len(result.jobs),
            result.listing_complete,
            result.list_pages,
        )
        return result
