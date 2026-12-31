"""Adapter protocol and shared result types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from jobseek.models import RawJob

# Bot-challenge / WAF markers. On hit: stop the board for this run (no bypass).
_CHALLENGE_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "challenge-platform",
    "attention required",
    "access denied",
    "verify you are human",
    "captcha",
    "perimeterx",
    "_pxhd",
    "akamai",
    "bot detection",
    "enable javascript and cookies",
)


@dataclass
class AdapterResult:
    jobs: list[RawJob] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    raw_status: int | None = None
    request_key: str = ""
    # Completeness signals — incomplete boards must not trigger removals.
    listing_complete: bool = True
    hydration_complete: bool = True
    details_requested: int = 0
    details_cached: int = 0
    details_fetched: int = 0
    list_pages: int = 0
    timing: dict[str, float] = field(default_factory=dict)


class JobAdapter(Protocol):
    name: str

    def fetch_company(self, company: dict) -> AdapterResult: ...


def looks_like_bot_challenge(
    status_code: int | None,
    body: str | None,
    *,
    content_type: str | None = None,
) -> bool:
    """Return True when the response looks like a rate-limit or bot wall.

    Adapters must stop the board for the run when this is True — no CAPTCHA
    solving, challenge bypass, proxy rotation, or credentialed sessions.
    """
    if status_code in (401, 403, 429):
        return True
    text = (body or "")[:4000].casefold()
    if not text:
        return False
    ctype = (content_type or "").casefold()
    # JSON APIs returning auth errors are handled by status; HTML walls matter.
    if "json" in ctype and status_code == 200:
        return False
    return any(marker in text for marker in _CHALLENGE_MARKERS)
