"""Detect ATS provider from a company careers URL."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from jobseek.adapters.rss import discover_feed_url
from jobseek.http_client import RateLimitedClient

KNOWN_ATS_APEXES = {
    "greenhouse.io": "greenhouse",
    "lever.co": "lever",
    "ashbyhq.com": "ashby",
    "myworkdayjobs.com": "workday",
    "workday.com": "workday",
    "smartrecruiters.com": "smartrecruiters",
    "workable.com": "workable",
    "rippling.com": "rippling",
    "gem.com": "gem",
    "amazon.jobs": "amazon",
    "teamtailor.com": "teamtailor",
    "avature.net": "avature",
    "eightfold.ai": "eightfold",
}

_GH_BOARD = re.compile(
    r"(?:boards(?:-api)?|job-boards)\.greenhouse\.io/([a-zA-Z0-9_-]+)", re.I
)
_LEVER_BOARD = re.compile(r"jobs\.lever\.co/([a-zA-Z0-9_-]+)", re.I)
_ASHBY_BOARD = re.compile(r"jobs\.ashbyhq\.com/([a-zA-Z0-9_-]+)", re.I)
_WORKABLE_BOARD = re.compile(
    r"(?:apply|jobs)\.workable\.com/([a-zA-Z0-9_-]+)/?", re.I
)
_RIPPLING_BOARD = re.compile(
    r"ats\.rippling\.com/(?:api/v2/board/)?([a-zA-Z0-9_-]+)", re.I
)
_GEM_BOARD = re.compile(r"jobs\.gem\.com/([a-zA-Z0-9_-]+)/?", re.I)
_TEAMTAILOR_BOARD = re.compile(
    r"https?://([a-z0-9.-]+\.teamtailor\.com)",
    re.I,
)
_AMAZON_HOST = re.compile(r"https?://(?:www\.)?amazon\.jobs", re.I)
# Guest board URL: https://{tenant}.wdN.myworkdayjobs.com/{site}/...
_WORKDAY_BOARD = re.compile(
    r"https?://([a-z0-9.-]+\.myworkdayjobs\.com)/(?:[a-z]{2}(?:-[A-Z]{2})/)?([A-Za-z0-9_-]+)",
    re.I,
)


@dataclass
class Detection:
    ats: str
    board_token: str | None
    evidence_url: str
    confidence: str  # high | medium | low


def _workday_token_from_url(url: str) -> str | None:
    """Return host/tenant/site token when the URL is a Workday guest board."""
    match = _WORKDAY_BOARD.search(url)
    if not match:
        return None
    host = match.group(1).lower()
    site = match.group(2)
    if site.lower() in {"wday", "cxs", "en-us", "en-ca", "fr-ca"}:
        return None
    tenant = host.split(".")[0]
    if not tenant:
        return None
    return f"{host}/{tenant}/{site}"


def _token_from_url(provider: str, url: str) -> str | None:
    if provider == "workday":
        return _workday_token_from_url(url)
    if provider == "amazon":
        return "amazon" if _AMAZON_HOST.search(url) else "amazon"
    if provider == "teamtailor":
        match = _TEAMTAILOR_BOARD.search(url)
        if not match:
            parts = urlsplit(url)
            host = (parts.netloc or "").lower()
            if host.endswith(".teamtailor.com"):
                # board_token style: subdomain without .teamtailor.com
                return host[: -len(".teamtailor.com")] or host
            return None
        host = match.group(1).lower()
        if host.endswith(".teamtailor.com"):
            return host[: -len(".teamtailor.com")]
        return host
    if provider == "avature":
        parts = urlsplit(url)
        host = (parts.netloc or "").lower()
        path = parts.path or ""
        if not host:
            return None
        # Prefer host + /careers path segment when present.
        lower = path.casefold()
        idx = lower.find("/careers")
        if idx >= 0:
            return f"{host}{path[: idx + len('/careers')]}".rstrip("/")
        return host
    patterns = {
        "greenhouse": _GH_BOARD,
        "lever": _LEVER_BOARD,
        "ashby": _ASHBY_BOARD,
        "workable": _WORKABLE_BOARD,
        "rippling": _RIPPLING_BOARD,
        "gem": _GEM_BOARD,
    }
    pattern = patterns.get(provider)
    if not pattern:
        return None
    match = pattern.search(url)
    return match.group(1) if match else None


def classify_host(url: str) -> Detection | None:
    parts = urlsplit(url.strip())
    host = (parts.netloc or "").lower()
    if not host:
        return None
    # Employer-hosted Avature portals (jobs.ea.com) are not on avature.net.
    if host.endswith(".ea.com") or host == "jobs.ea.com":
        token = _token_from_url("avature", url)
        return Detection("avature", token, url, "high" if token else "medium")
    # Eightfold career hosts (apply.careers.microsoft.com, careers.qualcomm.com).
    if "/careers/sitemap.xml" in url or "domain=microsoft.com" in url or "domain=qualcomm.com" in url:
        if "microsoft" in host or "qualcomm" in host or host.endswith("eightfold.ai"):
            return Detection("eightfold", host, url, "medium")
    for apex, provider in KNOWN_ATS_APEXES.items():
        # Exact apex or real subdomain. Reject lookalikes.
        if not (host == apex or host.endswith("." + apex)):
            continue
        token = _token_from_url(provider, url)
        confidence = "high" if token else "low"
        return Detection(provider, token, url, confidence)
    return None


def detect_from_html(html: str, base_url: str) -> Detection | None:
    direct = classify_host(base_url)
    if direct and direct.board_token:
        return direct
    patterns = [
        (_GH_BOARD, "greenhouse"),
        (_LEVER_BOARD, "lever"),
        (_ASHBY_BOARD, "ashby"),
        (_WORKABLE_BOARD, "workable"),
        (_RIPPLING_BOARD, "rippling"),
        (_GEM_BOARD, "gem"),
    ]
    for pattern, provider in patterns:
        match = pattern.search(html) or pattern.search(base_url)
        if match:
            return Detection(provider, match.group(1), match.group(0), "medium")
    # Paradox career sites: SSR __PRELOAD_STATE__ + cdn.sites.paradox.ai.
    # Prefer Paradox over Workday apply-link hints embedded on the same page
    # (Intact and similar: public Paradox site posts to Workday apply URLs).
    from jobseek.adapters.paradox import is_paradox_html, parse_paradox_base

    if is_paradox_html(html):
        host = parse_paradox_base({"careers_url": base_url})
        token = None
        if host:
            token = urlsplit(host).netloc
        if not token:
            parts = urlsplit(base_url)
            token = (parts.netloc or "").lower() or None
        return Detection("paradox", token, base_url, "high" if token else "medium")
    wd = _WORKDAY_BOARD.search(html) or _WORKDAY_BOARD.search(base_url)
    if wd:
        token = _workday_token_from_url(wd.group(0))
        if token:
            return Detection("workday", token, wd.group(0), "medium")
    feed = discover_feed_url(html, base_url)
    if feed:
        return Detection("rss", feed, feed, "medium")
    # iframe / script hints (host only — low confidence, never auto-enable)
    # Avature markers on employer-hosted portals (before generic host classify).
    if "avature" in html.casefold() or "avacdn.net" in html.casefold():
        token = _token_from_url("avature", base_url)
        return Detection("avature", token, base_url, "medium" if token else "low")

    hints = (
        ("greenhouse.io", "greenhouse"),
        ("lever.co", "lever"),
        ("ashbyhq.com", "ashby"),
        ("workable.com", "workable"),
        ("rippling.com", "rippling"),
        ("jobs.gem.com", "gem"),
        ("myworkdayjobs.com", "workday"),
        ("cdn.sites.paradox.ai", "paradox"),
        ("olivia.paradox.ai", "paradox"),
        ("amazon.jobs", "amazon"),
        ("teamtailor.com", "teamtailor"),
        ("avature.net", "avature"),
        ("avacdn.net", "avature"),
    )
    for needle, provider in hints:
        if needle in html:
            token = None
            if provider == "paradox":
                parts = urlsplit(base_url)
                token = (parts.netloc or "").lower() or None
            return Detection(provider, token, base_url, "low")
    return classify_host(base_url)


def detect_careers_page(
    careers_url: str, client: RateLimitedClient | None = None
) -> Detection | None:
    owned = client is None
    client = client or RateLimitedClient()
    try:
        immediate = classify_host(careers_url)
        if immediate and immediate.board_token:
            return immediate
        resp = client.get(careers_url)
        # Followed redirects: classify final URL
        final = classify_host(resp.url)
        if final and (final.board_token or final.confidence == "high"):
            return final
        return detect_from_html(resp.text, resp.url or careers_url)
    finally:
        if owned:
            client.close()
