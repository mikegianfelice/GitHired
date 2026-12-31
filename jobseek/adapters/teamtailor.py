"""Teamtailor public jobs.json feed adapter (e.g. vention.na.teamtailor.com).

Anonymous JSON Feed at ``https://{board}.teamtailor.com/jobs.json`` includes
schema.org JobPosting payloads under ``_jobposting``. robots.txt allows
``/jobs.json`` (only app/messenger/internal paths are disallowed). On 429 or a
bot challenge the board stops for the run.
"""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urlsplit

from jobseek.adapters.base import AdapterResult, looks_like_bot_challenge
from jobseek.filters.salary import (
    apply_salary_info_to_raw,
    currency_hint_from_location,
    extract_salary_from_text,
    strip_html,
)
from jobseek.http_client import RateLimitedClient
from jobseek.models import RawJob

logger = logging.getLogger("jobseek.adapters.teamtailor")

_DEFAULT_LIST_BUDGET_S = 30.0
_CA_COUNTRY_CODES = {"CA", "CAN", "CANADA"}


def parse_teamtailor_host(company: dict[str, Any]) -> str | None:
    """Resolve ``{subdomain}.teamtailor.com`` host from company config."""
    for key in ("teamtailor_host", "board_token", "site_slug", "careers_url"):
        raw = (company.get(key) or "").strip()
        if not raw:
            continue
        if "://" not in raw and "teamtailor.com" not in raw.casefold():
            # board_token like "vention.na" → vention.na.teamtailor.com
            host = raw.strip("/").lower()
            if host.endswith(".teamtailor.com"):
                return host
            return f"{host}.teamtailor.com"
        if "://" not in raw:
            raw = "https://" + raw.lstrip("/")
        parts = urlsplit(raw)
        host = (parts.netloc or "").lower()
        if host.endswith(".teamtailor.com"):
            return host
    return None


def jobs_feed_url(host: str) -> str:
    return f"https://{host.rstrip('/')}/jobs.json"


def _country_code(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().upper()


def locations_from_jobposting(jp: dict[str, Any]) -> tuple[str | None, bool]:
    """Return (location_text, has_canada_signal) from JobPosting JSON-LD."""
    raw = jp.get("jobLocation")
    places = raw if isinstance(raw, list) else ([raw] if raw else [])
    formatted: list[str] = []
    has_canada = False
    for place in places:
        if not isinstance(place, dict):
            if isinstance(place, str) and place.strip():
                formatted.append(place.strip())
                if "canada" in place.casefold() or place.strip().upper() in _CA_COUNTRY_CODES:
                    has_canada = True
            continue
        addr = place.get("address") if isinstance(place.get("address"), dict) else place
        if not isinstance(addr, dict):
            continue
        country = _country_code(addr.get("addressCountry"))
        if country in _CA_COUNTRY_CODES or "CANADA" in country:
            has_canada = True
        parts = [
            str(addr.get("addressLocality") or "").strip(),
            str(addr.get("addressRegion") or "").strip(),
            str(addr.get("addressCountry") or "").strip(),
        ]
        text = ", ".join(p for p in parts if p)
        if text and text not in formatted:
            formatted.append(text)
    loc_type = str(jp.get("jobLocationType") or "")
    out = "; ".join(formatted) if formatted else None
    if "TELECOMMUTE" in loc_type.upper():
        if out and "remote" not in out.casefold():
            out = f"{out} (Remote)"
        elif not out:
            out = "Remote"
    return out, has_canada


def normalize_teamtailor_job(
    *,
    company_name: str,
    item: dict[str, Any],
    require_canada: bool,
) -> RawJob | None:
    title = (item.get("title") or "").strip()
    url = (item.get("url") or "").strip()
    if not title or not url.startswith("http"):
        return None

    jp = item.get("_jobposting") if isinstance(item.get("_jobposting"), dict) else {}
    location_raw, has_canada = locations_from_jobposting(jp)
    if require_canada and not has_canada:
        # Multi-location postings: keep only when a Canada address is present.
        return None

    description = ""
    if isinstance(jp.get("description"), str) and jp["description"].strip():
        description = strip_html(jp["description"]).strip()
    elif isinstance(item.get("content_html"), str) and item["content_html"].strip():
        description = strip_html(item["content_html"]).strip()

    hint = currency_hint_from_location(location_raw)
    salary_raw = smin = smax = scur = None
    # Prefer structured baseSalary when present; never invent.
    base = jp.get("baseSalary")
    if isinstance(base, dict):
        value = base.get("value")
        currency = base.get("currency")
        if isinstance(value, dict):
            amin = value.get("minValue")
            amax = value.get("maxValue")
            from jobseek.filters.salary import from_structured

            info = from_structured(
                amin=float(amin) if amin is not None else None,
                amax=float(amax) if amax is not None else None,
                currency=str(currency) if currency else None,
                interval=str(value.get("unitText") or base.get("unitText") or "") or None,
                raw=str(base),
                source="structured_ats",
            )
            salary_raw, smin, smax, scur = apply_salary_info_to_raw(info=info)
    if salary_raw is None and description:
        salary_raw, smin, smax, scur = apply_salary_info_to_raw(
            info=extract_salary_from_text(
                description, currency_hint=hint, location_hint=location_raw
            )
        )

    job_id = str(item.get("id") or "").strip()
    # Prefer numeric path id from URL when UUID-only feed id is awkward.
    path_tail = url.rstrip("/").split("/")[-1]
    numeric = path_tail.split("-", 1)[0]
    if numeric.isdigit():
        job_id = numeric

    posted = item.get("date_published") or jp.get("datePosted")
    posted_s = None
    if isinstance(posted, str) and posted.strip():
        posted_s = posted.strip()[:10]

    return RawJob(
        company=company_name,
        title=title,
        url=url.split("?")[0],
        apply_url=url.split("?")[0],
        source="teamtailor",
        ats_provider="teamtailor",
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
            "url": url,
            "jobLocation": jp.get("jobLocation"),
        },
        description_complete=bool(description),
    )


class TeamtailorAdapter:
    """Public Teamtailor jobs.json feed adapter."""

    name = "teamtailor"

    def __init__(
        self,
        client: RateLimitedClient | None = None,
        *,
        list_budget_s: float | None = _DEFAULT_LIST_BUDGET_S,
        min_interval_s: float | None = None,
    ) -> None:
        self.client = client or RateLimitedClient(
            min_interval_s=min_interval_s if min_interval_s is not None else 0.5,
            max_retries=0,
        )
        self.list_budget_s = list_budget_s

    def fetch_company(self, company: dict[str, Any]) -> AdapterResult:
        host = parse_teamtailor_host(company)
        company_name = str(company.get("name") or "").strip() or "Unknown"
        if not host:
            return AdapterResult(
                errors=[
                    f"teamtailor: missing board_token/careers_url for {company_name}"
                ]
            )

        require_ca = company.get("teamtailor_require_canada")
        if require_ca is None:
            require_ca = True
        else:
            require_ca = bool(require_ca)

        result = AdapterResult(request_key=f"teamtailor:{host}")
        list_t0 = time.monotonic()
        url = jobs_feed_url(host)
        try:
            if (
                self.list_budget_s is not None
                and (time.monotonic() - list_t0) > self.list_budget_s
            ):
                result.errors.append(f"teamtailor {company_name}: list budget exceeded")
                result.listing_complete = False
                return result

            try:
                resp = self.client.get(
                    url,
                    headers={"Accept": "application/feed+json, application/json"},
                )
            except Exception as exc:  # noqa: BLE001
                result.errors.append(f"teamtailor {company_name}: {exc}")
                result.listing_complete = False
                return result

            result.raw_status = resp.status_code
            result.list_pages = 1
            body = resp.text or ""
            if looks_like_bot_challenge(resp.status_code, body):
                result.errors.append(
                    f"teamtailor {company_name}: stopped on HTTP {resp.status_code} "
                    "(rate limit or bot challenge)"
                )
                result.listing_complete = False
                return result
            if resp.status_code != 200:
                result.errors.append(
                    f"teamtailor {company_name}: HTTP {resp.status_code}"
                )
                result.listing_complete = False
                return result

            try:
                payload = resp.json()
            except Exception as exc:  # noqa: BLE001
                result.errors.append(
                    f"teamtailor {company_name}: invalid JSON ({exc})"
                )
                result.listing_complete = False
                return result
            if not isinstance(payload, dict):
                result.errors.append(
                    f"teamtailor {company_name}: unexpected payload type"
                )
                result.listing_complete = False
                return result

            items = payload.get("items") or []
            if not isinstance(items, list):
                result.errors.append(f"teamtailor {company_name}: items not a list")
                result.listing_complete = False
                return result

            for item in items:
                if not isinstance(item, dict):
                    continue
                raw = normalize_teamtailor_job(
                    company_name=company_name,
                    item=item,
                    require_canada=require_ca,
                )
                if raw is not None:
                    result.jobs.append(raw)
            result.listing_complete = True
        finally:
            result.timing["list_s"] = round(time.monotonic() - list_t0, 2)

        logger.info(
            "teamtailor fetch company=%s host=%s jobs=%s complete=%s",
            company_name,
            host,
            len(result.jobs),
            result.listing_complete,
        )
        return result
