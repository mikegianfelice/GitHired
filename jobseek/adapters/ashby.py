"""Ashby public job board API adapter."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from jobseek.adapters.base import AdapterResult
from jobseek.filters.salary import (
    apply_salary_info_to_raw,
    currency_hint_from_location,
    extract_salary_from_text,
    strip_html,
)
from jobseek.http_client import RateLimitedClient
from jobseek.models import RawJob

# Official Public Job Posting API:
# GET .../posting-api/job-board/{board}?includeCompensation=true
# Compensation lives under jobs[].compensation with summaryComponents and
# compensationTiers[].components — never treat equity/bonus/commission as base.
_ANNUAL_INTERVALS = frozenset({"1 YEAR"})
_BASE_SALARY_TYPE = "Salary"
_CAD_TOKEN = re.compile(r"\b(?:CAD|CDN)\b|C\$|CA\$", re.I)
_USD_TOKEN = re.compile(r"\b(?:USD)\b|US\$", re.I)
# "base salary … USD" / "USD … base" — structured USD corroborated in prose.
_EXPLICIT_USD_BASE = re.compile(
    r"(?:base\s+salary|salary\s+range|annual\s+base).{0,40}\bUSD\b|"
    r"\bUSD\b.{0,40}(?:base\s+salary|salary\s+range|annual\s+base)",
    re.I | re.S,
)


# Ashby addressRegion → short province codes for Canada-facing labels.
_CA_REGION_TO_CODE: dict[str, str] = {
    "ontario": "ON",
    "on": "ON",
    "quebec": "QC",
    "québec": "QC",
    "qc": "QC",
    "british columbia": "BC",
    "bc": "BC",
    "alberta": "AB",
    "ab": "AB",
    "manitoba": "MB",
    "mb": "MB",
    "saskatchewan": "SK",
    "sk": "SK",
    "nova scotia": "NS",
    "ns": "NS",
    "new brunswick": "NB",
    "nb": "NB",
    "newfoundland": "NL",
    "newfoundland and labrador": "NL",
    "nl": "NL",
    "prince edward island": "PE",
    "pe": "PE",
    "yukon": "YT",
    "yt": "YT",
    "northwest territories": "NT",
    "nt": "NT",
    "nunavut": "NU",
    "nu": "NU",
}
_REMOTE_PREFIX = re.compile(r"^(?:remote\s*[:\-–—]\s*)", re.I)
_REMOTE_WRAPPED = re.compile(r"^remote\s*\((.+)\)$", re.I)


def _postal_address(address: Any) -> dict[str, Any]:
    if not isinstance(address, dict):
        return {}
    postal = address.get("postalAddress")
    if isinstance(postal, dict):
        return postal
    return address


def _format_ashby_place(
    location_name: str | None,
    address: Any = None,
    *,
    prefer_short_province: bool = True,
) -> str | None:
    """Build a single place label from Ashby location + optional postalAddress."""
    postal = _postal_address(address)
    city = str(postal.get("addressLocality") or "").strip()
    region = str(postal.get("addressRegion") or "").strip()
    country = str(postal.get("addressCountry") or "").strip()
    region_code = _CA_REGION_TO_CODE.get(region.casefold()) if region else None
    if city and prefer_short_province and region_code:
        return f"{city}, {region_code}"
    if city and region:
        return f"{city}, {region}"
    if city and country:
        return f"{city}, {country}"

    name = (location_name or "").strip()
    if name:
        # "Remote: Canada" / "Remote (Canada)" → "Canada" for the Canada-facing clause.
        wrapped = _REMOTE_WRAPPED.match(name)
        if wrapped:
            return wrapped.group(1).strip() or name
        cleaned = _REMOTE_PREFIX.sub("", name).strip()
        return cleaned or name
    if country:
        return country
    if region_code:
        return region_code
    if region:
        return region
    return None


def _place_suggests_canada(location_name: str | None, address: Any = None) -> bool:
    """True when an Ashby place (name or address fields) is Canada-facing."""
    if _location_suggests_canada(location_name):
        return True
    postal = _postal_address(address)
    blob = " ".join(
        str(postal.get(k) or "")
        for k in ("addressLocality", "addressRegion", "addressCountry")
    )
    return _location_suggests_canada(blob)


def _secondary_entries(job: dict[str, Any]) -> list[tuple[str | None, Any]]:
    """Normalize secondaryLocations to (location_name, address) pairs."""
    raw = job.get("secondaryLocations") or []
    if not isinstance(raw, list):
        return []
    out: list[tuple[str | None, Any]] = []
    for item in raw:
        if isinstance(item, str):
            if item.strip():
                out.append((item.strip(), None))
            continue
        if not isinstance(item, dict):
            continue
        name = item.get("location") or item.get("name")
        name_s = str(name).strip() if name else None
        addr = item.get("address")
        if name_s or addr:
            out.append((name_s, addr))
    return out


def _location(job: dict[str, Any]) -> str | None:
    """Structured Ashby location, including Canada secondaryLocations.

    Boards often set primary ``location`` to ``United States`` while
    ``secondaryLocations`` lists Canada (sometimes with city/province in
    ``address.postalAddress``). Surface an honest Canada-facing label so
    downstream eligibility does not drop these as US-only — e.g.
    ``Toronto, ON (also United States)``.
    """
    primary_name: str | None = None
    loc = job.get("location")
    if isinstance(loc, str) and loc.strip():
        primary_name = loc.strip()
    if not primary_name:
        locs = job.get("locations") or []
        if isinstance(locs, list) and locs:
            names = []
            for item in locs:
                if isinstance(item, str) and item.strip():
                    names.append(item.strip())
                elif isinstance(item, dict) and item.get("name"):
                    names.append(str(item["name"]).strip())
            if names:
                primary_name = ", ".join(names)

    primary_address = job.get("address")
    # Prefer the board's location string for the primary clause. Do not let a
    # US office postalAddress (e.g. San Francisco) replace "United States".
    if primary_name:
        primary_label: str | None = primary_name
    else:
        primary_label = _format_ashby_place(None, primary_address)
        if not primary_label and isinstance(primary_address, dict):
            postal = primary_address.get("postalAddress")
            if postal:
                primary_label = str(postal)

    # Canada evidence may still live only on the primary postalAddress.
    if (
        primary_label
        and not _location_suggests_canada(primary_label)
        and _place_suggests_canada(None, primary_address)
    ):
        addr_label = _format_ashby_place(None, primary_address)
        if addr_label and _location_suggests_canada(addr_label):
            primary_label = addr_label

    secondaries = _secondary_entries(job)
    canada_secondaries: list[str] = []
    for sec_name, sec_addr in secondaries:
        if not _place_suggests_canada(sec_name, sec_addr):
            continue
        label = _format_ashby_place(sec_name, sec_addr)
        if label:
            canada_secondaries.append(label)

    # Prefer a Canada secondary with city/province detail over bare "Canada".
    def _detail_rank(label: str) -> tuple[int, int]:
        has_comma = 1 if "," in label else 0
        return (has_comma, len(label))

    if canada_secondaries and not _location_suggests_canada(primary_label):
        canada_secondaries.sort(key=_detail_rank, reverse=True)
        ca = canada_secondaries[0]
        also = _REMOTE_PREFIX.sub("", (primary_label or "").strip()).strip()
        if also and also.casefold() != ca.casefold():
            return f"{ca} (also {also})"
        return ca

    # Primary already Canada-facing (or no Canada secondary): keep primary.
    if primary_label:
        return primary_label
    return None


def _location_suggests_canada(location_raw: str | None) -> bool:
    """True when primary location text is Canada-facing (not US-only)."""
    blob = (location_raw or "").casefold()
    if not blob.strip():
        return False
    markers = (
        "canada",
        "toronto",
        "vancouver",
        "montréal",
        "montreal",
        "ottawa",
        "calgary",
        "edmonton",
        "ontario",
        "british columbia",
        "quebec",
        "québec",
        "alberta",
        "manitoba",
        "saskatchewan",
        "nova scotia",
    )
    return any(m in blob for m in markers)


def _location_suggests_usa(location_raw: str | None) -> bool:
    """True when primary location is US-facing and not also Canada-labeled."""
    blob = (location_raw or "").casefold()
    if not blob.strip() or _location_suggests_canada(location_raw):
        return False
    markers = (
        "united states",
        "u.s.a",
        "u.s.",
        "usa",
        "us -",
        "us remote",
        "remote - us",
        "remote, us",
    )
    if any(m in blob for m in markers):
        return True
    # Bare "US - Remote" / leading "US "
    return bool(re.match(r"^\s*us\b", blob))


def _tier_matches_labels(tier: dict[str, Any], labels: tuple[str, ...]) -> bool:
    label = _tier_label(tier).casefold()
    return any(token in label for token in labels)


_CANADA_TIER_LABELS = ("canada", "canadian")
_USA_TIER_LABELS = (
    "united states",
    "u.s.",
    "usa",
    "us -",
    "us,",
    "california",
    "new york",
    "all other states",
)


def _canada_tier_components(compensation: dict[str, Any]) -> list[Any] | None:
    """Return salary components from Canada-labeled tiers, if any."""
    tiers = compensation.get("compensationTiers") or []
    if not isinstance(tiers, list):
        return None
    out: list[Any] = []
    for tier in tiers:
        if not isinstance(tier, dict):
            continue
        if not _tier_matches_labels(tier, _CANADA_TIER_LABELS):
            continue
        comps = tier.get("components") or []
        if isinstance(comps, list):
            out.extend(comps)
    return out or None


def _usa_tier_components(compensation: dict[str, Any]) -> list[Any] | None:
    """Return salary components from USA-labeled tiers, if any."""
    tiers = compensation.get("compensationTiers") or []
    if not isinstance(tiers, list):
        return None
    out: list[Any] = []
    for tier in tiers:
        if not isinstance(tier, dict):
            continue
        if not _tier_matches_labels(tier, _USA_TIER_LABELS):
            continue
        comps = tier.get("components") or []
        if isinstance(comps, list):
            out.extend(comps)
    return out or None


def _compensation_prose(compensation: dict[str, Any] | None, description: str | None) -> str:
    """Concatenate employer-authored compensation prose (not currencyCode fields)."""
    parts: list[str] = []
    if isinstance(compensation, dict):
        for key in (
            "compensationTiersSummary",
            "scrapeableCompensationSalarySummary",
        ):
            val = compensation.get(key)
            if val:
                parts.append(str(val))
        for tier in compensation.get("compensationTiers") or []:
            if not isinstance(tier, dict):
                continue
            for key in ("tierSummary", "title", "additionalInformation", "summary"):
                val = tier.get(key)
                if val:
                    parts.append(str(val))
            for comp in tier.get("components") or []:
                if isinstance(comp, dict) and comp.get("summary"):
                    parts.append(str(comp["summary"]))
    if description:
        parts.append(strip_html(description))
    return "\n".join(parts)


def _reconcile_structured_currency(
    smin: float | None,
    smax: float | None,
    scur: str | None,
    *,
    location_raw: str | None,
    compensation: dict[str, Any] | None,
    description: str | None,
) -> tuple[float | None, float | None, str | None]:
    """Align structured currencyCode with Canada/US location + employer prose.

    Hopper (and similar) stamp ``currencyCode=USD`` on Canada Remote postings
    while tier summaries explicitly quote CAD total/base bands. Montreal twins
    publish the same numeric base band as CAD. Relabel only when CAD is
    evidenced in prose and USD is not corroborated as the Canada base currency.

    When prose CAD and explicit USD-base language both appear for a Canada
    listing, refuse rather than guess.
    """
    if scur not in ("CAD", "USD") or smin is None and smax is None:
        return smin, smax, scur

    prose = _compensation_prose(compensation, description)
    loc_ca = _location_suggests_canada(location_raw)

    if loc_ca and scur == "USD":
        prose_cad = bool(_CAD_TOKEN.search(prose))
        prose_usd_base = bool(_EXPLICIT_USD_BASE.search(prose))
        # Canada-named tiers that themselves declare USD (e.g. Cohere Senior
        # Staff DE) are employer-explicit — keep USD.
        canada_comps = (
            _canada_tier_components(compensation) if isinstance(compensation, dict) else None
        )
        canada_tier_usd = False
        if canada_comps:
            for raw in canada_comps:
                if not isinstance(raw, dict) or not _is_annual_base_salary(raw):
                    continue
                code = str(raw.get("currencyCode") or raw.get("currency") or "").strip().upper()
                if code == "USD":
                    canada_tier_usd = True
                    break
        if canada_tier_usd:
            return smin, smax, "USD"
        if prose_cad and prose_usd_base:
            # Conflicting explicit signals — do not invent a currency.
            return None, None, None
        if prose_cad:
            # Same numeric base band; currencyCode was wrong relative to prose
            # (Hopper Canada Remote vs Montréal CAD twin).
            return smin, smax, "CAD"

    return smin, smax, scur


def _tier_label(tier: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("title", "tierSummary", "name", "label"):
        val = tier.get(key)
        if val:
            parts.append(str(val))
    return " ".join(parts)


def _annotate_location_arrangement(item: dict[str, Any], loc: str | None) -> str | None:
    """Prefer Ashby workplaceType over the isRemote boolean when labeling location.

    Cohere (and others) set isRemote=true with workplaceType=Hybrid. Annotating
    "(Remote)" from isRemote alone poisons downstream arrangement inference.
    """
    workplace = str(item.get("workplaceType") or item.get("workplace") or "").strip().casefold()
    is_remote = item.get("isRemote")
    base = (loc or "").strip() or None

    if workplace == "hybrid":
        if base and "hybrid" not in base.casefold():
            return f"{base} (Hybrid)"
        return base or "Hybrid"
    if workplace in {"onsite", "on-site", "office"}:
        return base
    if workplace == "remote" or is_remote:
        if base and "remote" not in base.casefold() and "hybrid" not in base.casefold():
            return f"{base} (Remote)"
        if not base:
            return "Remote"
    return base


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _is_annual_base_salary(component: dict[str, Any]) -> bool:
    """True only for annual Salary components — never equity/bonus/commission/hourly."""
    if not isinstance(component, dict):
        return False
    if str(component.get("compensationType") or "").strip() != _BASE_SALARY_TYPE:
        return False
    interval = str(component.get("interval") or "").strip().upper()
    return interval in _ANNUAL_INTERVALS


def _salary_from_components(
    components: list[Any],
) -> tuple[str | None, float | None, float | None, str | None]:
    """Extract annual base salary from Ashby compensation components.

    Multiple Salary components are accepted only when they share one currency.
    In that case we take the employer-published envelope (min of mins, max of
    maxes) — the same aggregation Ashby puts in ``summaryComponents`` / the
    scrapeable salary summary. Mixed currencies are refused (no invented FX).
    """
    salaries: list[tuple[float | None, float | None, str]] = []
    for raw in components:
        if not isinstance(raw, dict) or not _is_annual_base_salary(raw):
            continue
        currency = str(raw.get("currencyCode") or raw.get("currency") or "").strip().upper()
        if currency not in ("CAD", "USD"):
            continue
        amin = _as_float(raw.get("minValue") if "minValue" in raw else raw.get("min"))
        amax = _as_float(raw.get("maxValue") if "maxValue" in raw else raw.get("max"))
        if amin is None and amax is None:
            continue
        salaries.append((amin, amax, currency))

    if not salaries:
        return None, None, None, None

    currencies = {c for _, _, c in salaries}
    if len(currencies) != 1:
        # Do not invent a cross-currency range.
        return None, None, None, None

    currency = next(iter(currencies))
    mins = [v for v, _, _ in salaries if v is not None]
    maxs = [v for _, v, _ in salaries if v is not None]
    smin = min(mins) if mins else None
    smax = max(maxs) if maxs else None
    if smin is None and smax is None:
        return None, None, None, None
    if smin is None:
        smin = smax
    if smax is None:
        smax = smin
    raw = f"{currency} {smin:g}-{smax:g}"
    return raw, smin, smax, currency


def _collect_tier_components(compensation: dict[str, Any]) -> list[Any]:
    tiers = compensation.get("compensationTiers") or []
    out: list[Any] = []
    if not isinstance(tiers, list):
        return out
    for tier in tiers:
        if not isinstance(tier, dict):
            continue
        comps = tier.get("components") or []
        if isinstance(comps, list):
            out.extend(comps)
    return out


def _salary_from_description(
    description: str,
    *,
    location_raw: str | None,
) -> tuple[str | None, float | None, float | None, str | None]:
    """Fall back to employer prose when Ashby omits structured compensation.

    Common on multi-geo boards (e.g. 1Password): CAD/USD bands only in description.
    Never invents amounts — shared extractor requires clear evidence.
    """
    plain = strip_html(description or "")
    if not plain.strip():
        return None, None, None, None
    hint = currency_hint_from_location(location_raw)
    info = extract_salary_from_text(
        plain, currency_hint=hint, location_hint=location_raw
    )
    return apply_salary_info_to_raw(info=info)


_TOTAL_COMP_RANGE = re.compile(
    r"annual\s+total\s+compensation[^\d]{0,40}"
    r"(?P<cur_a>CAD|USD|CDN)?\s*\$?\s*(?P<a>\d{2,3}(?:,\d{3})?(?:k)?|\d{3}(?:,\d{3})+)"
    r"[^\d]{1,24}"
    r"(?P<cur_b>CAD|USD|CDN)?\s*\$?\s*(?P<b>\d{2,3}(?:,\d{3})?(?:k)?|\d{3}(?:,\d{3})+)"
    r"(?:\s*(?P<cur_trail>CAD|USD|CDN))?",
    re.I,
)


def _parse_money_token(token: str) -> float | None:
    t = (token or "").strip().casefold().replace(",", "")
    if not t:
        return None
    mult = 1.0
    if t.endswith("k"):
        mult = 1000.0
        t = t[:-1]
    try:
        return float(t) * mult
    except ValueError:
        return None


def _extract_total_compensation(
    compensation: dict[str, Any] | None,
    description: str | None,
) -> tuple[float | None, float | None, str | None]:
    """Parse employer-stated total compensation separately from base Salary.

    Never returned as salary_min/max — filters must use base only.
    """
    prose = _compensation_prose(compensation, description)
    m = _TOTAL_COMP_RANGE.search(prose)
    if not m:
        return None, None, None
    amin = _parse_money_token(m.group("a"))
    amax = _parse_money_token(m.group("b"))
    if amin is None or amax is None:
        return None, None, None
    if amin > amax:
        amin, amax = amax, amin
    cur = None
    for g in ("cur_a", "cur_b", "cur_trail"):
        tok = m.group(g)
        if not tok:
            continue
        u = tok.upper()
        if u in ("CAD", "CDN"):
            cur = "CAD"
            break
        if u == "USD":
            cur = "USD"
            break
    if cur not in ("CAD", "USD"):
        return None, None, None
    return amin, amax, cur


def _annotate_salary_raw(
    raw: str | None,
    *,
    compensation: dict[str, Any] | None,
    description: str | None,
) -> str | None:
    """Append total_comp provenance to salary_raw without changing base amounts."""
    tmin, tmax, tcur = _extract_total_compensation(compensation, description)
    if tmin is None or tmax is None or not tcur:
        return raw
    tag = f"total_comp {tcur} {tmin:g}-{tmax:g}"
    if raw and tag in raw:
        return raw
    return f"{raw}; {tag}" if raw else tag


def _finalize_structured_salary(
    parsed: tuple[str | None, float | None, float | None, str | None],
    *,
    location_raw: str | None,
    compensation: dict[str, Any] | None,
    description: str | None,
) -> tuple[str | None, float | None, float | None, str | None] | None:
    """Apply currency reconciliation; return None to try the next source."""
    _, smin, smax, scur = parsed
    if smin is None and smax is None:
        return None
    smin, smax, scur = _reconcile_structured_currency(
        smin,
        smax,
        scur,
        location_raw=location_raw,
        compensation=compensation,
        description=description,
    )
    if smin is None and smax is None:
        # Ambiguous currency — fall through to description extraction.
        return None
    if smin is None:
        smin = smax
    if smax is None:
        smax = smin
    raw = f"{scur} {smin:g}-{smax:g}" if scur else None
    raw = _annotate_salary_raw(raw, compensation=compensation, description=description)
    return raw, smin, smax, scur


def _salary(
    job: dict[str, Any],
    *,
    description: str | None = None,
    location_raw: str | None = None,
) -> tuple[str | None, float | None, float | None, str | None]:
    """Parse advertised annual base salary from an Ashby job posting payload.

    Prefer verified structured ``compensation`` components; fall back to
    description text when structure is absent or multi-currency (refused).
    """
    loc = location_raw or _location(job)
    desc = description or ""
    compensation = job.get("compensation")
    if isinstance(compensation, dict):
        # Prefer geo-matched tiers. Ashby summaryComponents often envelopes
        # all bands (US + Canada) or stamps the wrong currencyCode on a
        # Canada Remote twin that publishes CAD in tier prose (Hopper).
        if _location_suggests_canada(loc):
            canada_comps = _canada_tier_components(compensation)
            if canada_comps:
                finalized = _finalize_structured_salary(
                    _salary_from_components(canada_comps),
                    location_raw=loc,
                    compensation=compensation,
                    description=desc,
                )
                if finalized is not None:
                    return finalized
        elif _location_suggests_usa(loc):
            usa_comps = _usa_tier_components(compensation)
            if usa_comps:
                finalized = _finalize_structured_salary(
                    _salary_from_components(usa_comps),
                    location_raw=loc,
                    compensation=compensation,
                    description=desc,
                )
                if finalized is not None:
                    return finalized

        # Prefer Ashby's published summary (already envelope-aggregated).
        summary = compensation.get("summaryComponents")
        if isinstance(summary, list) and summary:
            finalized = _finalize_structured_salary(
                _salary_from_components(summary),
                location_raw=loc,
                compensation=compensation,
                description=desc,
            )
            if finalized is not None:
                return finalized

        tier_comps = _collect_tier_components(compensation)
        if tier_comps:
            finalized = _finalize_structured_salary(
                _salary_from_components(tier_comps),
                location_raw=loc,
                compensation=compensation,
                description=desc,
            )
            if finalized is not None:
                return finalized

        # Legacy flat shape (minValue directly on compensation).
        if any(k in compensation for k in ("minValue", "maxValue", "min", "max")):
            finalized = _finalize_structured_salary(
                _salary_from_components(
                    [
                        {
                            "compensationType": _BASE_SALARY_TYPE,
                            "interval": "1 YEAR",
                            "currencyCode": compensation.get("currencyCode")
                            or compensation.get("currency"),
                            "minValue": compensation.get("minValue", compensation.get("min")),
                            "maxValue": compensation.get("maxValue", compensation.get("max")),
                        }
                    ]
                ),
                location_raw=loc,
                compensation=compensation,
                description=desc,
            )
            if finalized is not None:
                return finalized

    # Rare: tiers at job root (older fixtures / partner feeds).
    root_tiers = job.get("compensationTiers")
    if isinstance(root_tiers, list) and root_tiers:
        comps: list[Any] = []
        for tier in root_tiers:
            if isinstance(tier, dict):
                tier_comps = tier.get("components") or []
                if isinstance(tier_comps, list):
                    comps.extend(tier_comps)
                elif any(k in tier for k in ("minValue", "maxValue")):
                    # Mis-shaped tier used as a salary blob
                    comps.append(
                        {
                            "compensationType": _BASE_SALARY_TYPE,
                            "interval": "1 YEAR",
                            "currencyCode": tier.get("currencyCode") or tier.get("currency"),
                            "minValue": tier.get("minValue", tier.get("min")),
                            "maxValue": tier.get("maxValue", tier.get("max")),
                        }
                    )
        finalized = _finalize_structured_salary(
            _salary_from_components(comps),
            location_raw=loc,
            compensation=compensation if isinstance(compensation, dict) else None,
            description=desc,
        )
        if finalized is not None:
            return finalized

    # Legacy: job.salary flat object
    salary = job.get("salary")
    if isinstance(salary, dict):
        finalized = _finalize_structured_salary(
            _salary_from_components(
                [
                    {
                        "compensationType": _BASE_SALARY_TYPE,
                        "interval": "1 YEAR",
                        "currencyCode": salary.get("currencyCode") or salary.get("currency"),
                        "minValue": salary.get("minValue", salary.get("min")),
                        "maxValue": salary.get("maxValue", salary.get("max")),
                    }
                ]
            ),
            location_raw=loc,
            compensation=compensation if isinstance(compensation, dict) else None,
            description=desc,
        )
        if finalized is not None:
            return finalized

    raw, smin, smax, scur = _salary_from_description(desc, location_raw=loc)
    if smin is None and smax is None:
        return None, None, None, None
    raw = _annotate_salary_raw(
        raw,
        compensation=compensation if isinstance(compensation, dict) else None,
        description=desc,
    )
    return raw, smin, smax, scur


class AshbyAdapter:
    name = "ashby"

    def __init__(self, client: RateLimitedClient | None = None) -> None:
        self.client = client or RateLimitedClient()

    def fetch_company(self, company: dict) -> AdapterResult:
        board = (company.get("board_token") or company.get("site_slug") or "").strip()
        if not board:
            return AdapterResult(errors=[f"ashby: missing board_token for {company.get('name')}"])
        # Path-encode board tokens that contain spaces (e.g. "blackpoint cyber").
        board_path = quote(board, safe="")
        # Compensation is omitted unless includeCompensation=true (Ashby docs).
        url = (
            f"https://api.ashbyhq.com/posting-api/job-board/{board_path}"
            f"?includeCompensation=true"
        )
        result = AdapterResult(request_key=f"ashby:{board}")
        try:
            resp = self.client.get(url)
            result.raw_status = resp.status_code
            if resp.status_code != 200:
                result.errors.append(f"ashby {board}: HTTP {resp.status_code}")
                return result
            payload = resp.json()
            jobs = []
            if isinstance(payload, dict):
                jobs = payload.get("jobs") or payload.get("jobPostings") or []
            elif isinstance(payload, list):
                jobs = payload
            company_name = company.get("name") or board
            for item in jobs:
                if not isinstance(item, dict):
                    continue
                # Unpublished / unlisted postings occasionally appear; skip them.
                if item.get("isListed") is False:
                    continue
                title = (item.get("title") or item.get("name") or "").strip()
                job_url = (
                    item.get("jobUrl")
                    or item.get("applyUrl")
                    or item.get("externalLink")
                    or ""
                ).strip()
                job_id = str(item.get("id") or item.get("jobId") or "").strip() or None
                if not job_url and job_id:
                    job_url = f"https://jobs.ashbyhq.com/{board}/{job_id}"
                if not title or not job_url:
                    continue
                description = (
                    item.get("descriptionPlain")
                    or item.get("descriptionHtml")
                    or item.get("description")
                    or ""
                )
                loc = _annotate_location_arrangement(item, _location(item))
                salary_raw, smin, smax, scur = _salary(
                    item, description=str(description or ""), location_raw=loc
                )
                result.jobs.append(
                    RawJob(
                        company=company_name,
                        title=title,
                        url=job_url,
                        source="ashby",
                        ats_provider="ashby",
                        ats_job_id=job_id,
                        location_raw=loc,
                        apply_url=item.get("applyUrl") or job_url,
                        description=description,
                        salary_raw=salary_raw,
                        salary_min=smin,
                        salary_max=smax,
                        salary_currency=scur,
                        posted_date=(item.get("publishedAt") or item.get("updatedAt") or "")[:10]
                        or None,
                        raw_payload=item,
                        description_complete=bool(description and str(description).strip()),
                    )
                )
        except Exception as exc:  # noqa: BLE001
            result.errors.append(f"ashby {board}: {exc}")
        return result
