"""SmartRecruiters public postings API adapter (paginated list + optional detail)."""

from __future__ import annotations

from typing import Any

from jobseek.adapters.base import AdapterResult
from jobseek.filters.salary import (
    apply_salary_info_to_raw,
    currency_hint_from_location,
    extract_salary_from_text,
    strip_html,
)
from jobseek.http_client import RateLimitedClient
from jobseek.models import RawJob

_PAGE_LIMIT = 100
_MAX_OFFSET = 5000


_COUNTRY_LABELS = {
    "ca": "Canada",
    "can": "Canada",
    "us": "United States",
    "usa": "United States",
    "gb": "United Kingdom",
    "uk": "United Kingdom",
}


def _country_label(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    mapped = _COUNTRY_LABELS.get(text.casefold())
    return mapped or text


def _format_location_dict(loc: dict[str, Any]) -> str | None:
    """Build a location string from a SmartRecruiters location object.

    Public list payloads use singular ``location`` with ``fullLocation`` /
    city / region / country / remote — not ``locations`` / ``jobAdLocations``.
    Prefer employer-provided ``fullLocation`` when present; never invent cities.
    """
    full = loc.get("fullLocation")
    if isinstance(full, str) and full.strip():
        out = full.strip()
    else:
        parts = [
            loc.get("city"),
            loc.get("region") or loc.get("state"),
            _country_label(loc.get("country") or loc.get("countryCode")),
        ]
        out = ", ".join(str(p).strip() for p in parts if p and str(p).strip())
    if not out:
        # Remote-only rows sometimes omit city/country.
        if loc.get("remote") is True:
            return "Remote"
        return None
    # Preserve remote/hybrid signals when not already in the text.
    flags: list[str] = []
    out_cf = out.casefold()
    if loc.get("remote") is True and "remote" not in out_cf:
        flags.append("Remote")
    if loc.get("hybrid") is True and "hybrid" not in out_cf:
        flags.append("Hybrid")
    if flags:
        out = f"{out} ({', '.join(flags)})"
    return out


def _location(item: dict[str, Any]) -> str | None:
    """Extract location from list or detail payload (list-time geo for Canada filter)."""
    singular = item.get("location")
    if isinstance(singular, dict):
        formatted = _format_location_dict(singular)
        if formatted:
            return formatted
    if isinstance(singular, str) and singular.strip():
        return singular.strip()

    locs = item.get("jobAdLocations") or item.get("locations")
    if isinstance(locs, list) and locs:
        first = locs[0]
        if isinstance(first, dict):
            return _format_location_dict(first)
        if isinstance(first, str) and first.strip():
            return first.strip()
    return None


def _description_from_item(item: dict[str, Any]) -> str:
    desc = item.get("jobAd") or {}
    if not isinstance(desc, dict):
        return ""
    sections = desc.get("sections") or {}
    if isinstance(sections, dict):
        job_desc = sections.get("jobDescription") or {}
        if isinstance(job_desc, dict) and job_desc.get("text"):
            return strip_html(str(job_desc.get("text") or ""))
    raw = desc.get("jobDescription") or ""
    return strip_html(str(raw)) if raw else ""


def _absolute_url(item: dict[str, Any], token: str, posting_id: str) -> str:
    ref = item.get("ref")
    if isinstance(ref, dict) and ref.get("jobAd"):
        return str(ref.get("jobAd") or "").strip()
    if isinstance(ref, dict) and ref.get("self"):
        # API self link is not the apply URL; prefer public jobs host.
        pass
    absolute = (item.get("url") or "").strip()
    if absolute.startswith("http"):
        return absolute
    if posting_id:
        return f"https://jobs.smartrecruiters.com/{token}/{posting_id}"
    return absolute


class SmartRecruitersAdapter:
    name = "smartrecruiters"

    def __init__(self, client: RateLimitedClient | None = None) -> None:
        self.client = client or RateLimitedClient()

    def fetch_detail(
        self, board_token: str, posting_id: str
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Fetch one posting detail (description hydration)."""
        token = board_token.strip()
        pid = posting_id.strip()
        if not token or not pid:
            return None, "missing board_token or posting id"
        url = f"https://api.smartrecruiters.com/v1/companies/{token}/postings/{pid}"
        try:
            resp = self.client.get(url)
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

    def fetch_company(self, company: dict[str, Any]) -> AdapterResult:
        token = (company.get("board_token") or company.get("site_slug") or "").strip()
        if not token:
            return AdapterResult(
                errors=[f"smartrecruiters: missing board_token for {company.get('name')}"]
            )
        result = AdapterResult(request_key=f"smartrecruiters:{token}")
        offset = 0
        pages = 0
        try:
            while offset <= _MAX_OFFSET:
                url = (
                    f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
                    f"?limit={_PAGE_LIMIT}&offset={offset}"
                )
                resp = self.client.get(url)
                result.raw_status = resp.status_code
                pages += 1
                if resp.status_code != 200:
                    result.errors.append(
                        f"smartrecruiters {token}: HTTP {resp.status_code} at offset {offset}"
                    )
                    result.listing_complete = False
                    break
                try:
                    payload = resp.json()
                except Exception as exc:  # noqa: BLE001
                    result.errors.append(f"smartrecruiters {token}: invalid JSON ({exc})")
                    result.listing_complete = False
                    break
                jobs = payload.get("content") or payload.get("postings") or []
                if not isinstance(jobs, list):
                    result.errors.append(f"smartrecruiters {token}: postings not a list")
                    result.listing_complete = False
                    break
                if not jobs:
                    result.listing_complete = True
                    break
                for item in jobs:
                    if not isinstance(item, dict):
                        continue
                    title = (item.get("name") or "").strip()
                    id_ = str(item.get("id") or "").strip()
                    absolute = _absolute_url(item, token, id_)
                    if not title or not absolute:
                        continue
                    desc_s = _description_from_item(item)
                    location_raw = _location(item)
                    hint = currency_hint_from_location(location_raw)
                    salary_raw, smin, smax, scur = apply_salary_info_to_raw(
                        info=extract_salary_from_text(
                            desc_s, currency_hint=hint, location_hint=location_raw
                        )
                    )
                    result.jobs.append(
                        RawJob(
                            company=str(company.get("name") or token),
                            title=title,
                            url=absolute,
                            apply_url=absolute,
                            source="smartrecruiters",
                            ats_provider="smartrecruiters",
                            ats_job_id=id_ or None,
                            location_raw=location_raw,
                            description=desc_s or None,
                            salary_raw=salary_raw,
                            salary_min=smin,
                            salary_max=smax,
                            salary_currency=scur,
                            posted_date=item.get("releasedDate") or item.get("activatedOn"),
                            raw_payload=item,
                            description_complete=bool(desc_s.strip()),
                        )
                    )
                total = payload.get("totalFound")
                offset += len(jobs)
                if isinstance(total, int) and offset >= int(total):
                    result.listing_complete = True
                    break
                # Short page only ends the walk when total is unknown.
                if len(jobs) < _PAGE_LIMIT and not isinstance(total, int):
                    result.listing_complete = True
                    break
                if len(jobs) < _PAGE_LIMIT and isinstance(total, int) and offset < int(total):
                    # Partial page but total claims more — keep going once; if the
                    # next page is empty the empty-content branch completes.
                    continue
            else:
                result.listing_complete = False
                result.errors.append(
                    f"smartrecruiters {token}: stopped at offset {_MAX_OFFSET}"
                )
            result.list_pages = pages
            return result
        except Exception as exc:  # noqa: BLE001
            result.errors.append(f"smartrecruiters {token}: {exc}")
            result.listing_complete = False
            return result
