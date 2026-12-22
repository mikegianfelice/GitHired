"""Dedup identities: canonical key, ATS id, URL, company+title."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from jobseek.util.job_key import make_key, slugify

_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gh_src",
    "lever-source",
    "source",
    "ref",
    "referrer",
}

# Path segments that uniquely identify a posting when ats_job_id is absent.
_URL_JOB_ID = re.compile(
    r"(?:"
    r"/jobs/(\d{5,})"  # Greenhouse
    # Workday: /job/{title}_{req} or /job/{location}/{title}_{req}[/apply]
    r"|/job/(?:[^/]+/)?[^/]*_([Rr]?\d{5,})"
    r"|/job/([Rr]?\d{5,})(?:/|$)"  # Paradox career-site /job/R12345
    r"|/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"  # Lever UUID
    r")",
    re.I,
)


def canonical_url(url: str) -> str:
    if not url:
        return ""
    parts = urlsplit(url.strip())
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), path, urlencode(query), "")
    )


def strip_workday_apply_suffix(url: str) -> str:
    """Drop a trailing ``/apply`` on Workday hosts only.

    Paradox career sites reuse the Workday posting URL as ``applyURL`` with an
    extra ``/apply`` segment. Public ids hash ``(company, title, apply_url)``,
    so that suffix churned stable ids on Workday→Paradox migration. Lever and
    other ATS that legitimately end in ``/apply`` are left unchanged.
    """
    text = (url or "").strip()
    if not text:
        return text
    try:
        parts = urlsplit(text)
    except Exception:  # noqa: BLE001
        return text
    host = (parts.netloc or "").casefold()
    is_workday = (
        "myworkdayjobs.com" in host
        or host == "workday.com"
        or host.endswith(".workday.com")
    )
    if not is_workday:
        return text
    path = parts.path or ""
    stripped = path.rstrip("/")
    if not stripped.casefold().endswith("/apply"):
        return text
    new_path = stripped[: -len("/apply")] or "/"
    return urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, parts.fragment))


def extract_requisition_id(
    *,
    ats_job_id: str | None = None,
    url: str | None = None,
) -> str | None:
    """Return a stable employer requisition id when one is available.

    Prefers an explicit ATS job id; otherwise extracts from known ATS URL
    shapes (Workday ``_R12345``, Paradox ``/job/R12345``, Greenhouse numeric
    ids, Lever UUIDs).
    """
    if ats_job_id is not None:
        text = str(ats_job_id).strip()
        if text:
            return text
    if not url:
        return None
    match = _URL_JOB_ID.search(canonical_url(url))
    if not match:
        return None
    for group in match.groups():
        if group:
            return group
    return None


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value.strip().casefold())


def _disambiguator(
    *,
    ats_provider: str | None,
    ats_job_id: str | None,
    clean_url: str,
) -> str | None:
    """Stable suffix so same company+title twins (NY vs Toronto) stay distinct.

    ``make_key`` ignores URL for ASCII titles, which previously collapsed
    multi-geo postings into one row and produced Canada false positives.
    """
    if ats_provider and ats_job_id:
        id_slug = slugify(ats_job_id) or hashlib.sha1(
            ats_job_id.encode("utf-8")
        ).hexdigest()[:8]
        return f"{ats_provider}_{id_slug}"
    if clean_url:
        match = _URL_JOB_ID.search(clean_url)
        if match:
            for g in match.groups():
                if g:
                    return f"url_{slugify(g) or g.lower()}"
        digest = hashlib.sha1(clean_url.encode("utf-8")).hexdigest()[:8]
        return f"url_{digest}"
    return None


@dataclass(frozen=True)
class JobIdentity:
    canonical_key: str
    ats_provider: str | None
    ats_job_id: str | None
    url: str
    company_norm: str
    title_norm: str

    @classmethod
    def from_fields(
        cls,
        *,
        company: str,
        title: str,
        url: str,
        ats_provider: str | None = None,
        ats_job_id: str | None = None,
    ) -> "JobIdentity":
        clean_url = canonical_url(url)
        provider = (ats_provider or "").strip().lower() or None
        job_id = (str(ats_job_id).strip() if ats_job_id else None) or None
        base = make_key(company, title, clean_url)
        suffix = _disambiguator(
            ats_provider=provider, ats_job_id=job_id, clean_url=clean_url
        )
        canonical = f"{base}__{suffix}" if suffix else base
        return cls(
            canonical_key=canonical,
            ats_provider=provider,
            ats_job_id=job_id,
            url=clean_url,
            company_norm=normalize_text(company),
            title_norm=normalize_text(title),
        )
