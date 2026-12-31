"""Shared helpers for sitemap / RSS / JobPosting HTML adapters.

Polite anonymous crawling only: robots.txt at run start, one request at a
time per host (≥2s), stop the board on 429/403/challenge. No CAPTCHA solving,
challenge bypass, proxies, or cross-run cookies.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterator
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import Element, iterparse

from jobseek.adapters.base import looks_like_bot_challenge
from jobseek.filters.salary import strip_html
from jobseek.http_client import HttpResponse, RateLimitedClient

logger = logging.getLogger("jobseek.adapters.sitemap_common")

_DEFAULT_UA = (
    "GitHired-jobseek/0.2 (+personal job search; Canada tech discovery)"
)
_JSON_LD = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.I | re.S,
)
_NOINDEX_META = re.compile(
    r'<meta[^>]+name=["\']robots["\'][^>]+content=["\']([^"\']+)["\']',
    re.I,
)
_NOINDEX_META_ALT = re.compile(
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']robots["\']',
    re.I,
)
_CA_COUNTRY = {"CA", "CAN", "CANADA"}

# Phenom / SF paths that robots.txt disallow — never request these.
_BLOCKED_PATH_SNIPPETS = (
    "/services/",
    "/applybutton/",
    "/talentcommunity/",
    "/preapply/",
    "/phenomtrack",
    "/socialaut",
    "/iauth",
    "/chatbot",
    "/jobcart",
    "/applythankyou",
    "/px-widgets",
    "/api/apply",
    "/api/pcsx",
)


def local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


@dataclass
class RobotsRules:
    """Minimal RFC-9309-ish allow check for User-agent: * (longest match)."""

    raw: str
    allows: list[str] = field(default_factory=list)
    disallows: list[str] = field(default_factory=list)

    @classmethod
    def parse(cls, body: str) -> "RobotsRules":
        rules = cls(raw=body or "")
        in_star = False
        for raw in (body or "").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if ":" not in line:
                continue
            key, _, val = line.partition(":")
            key_l = key.strip().casefold()
            val = val.strip()
            if key_l == "user-agent":
                in_star = val == "*" or val.casefold() == "*"
                continue
            if not in_star:
                continue
            if key_l == "allow" and val:
                rules.allows.append(val)
            elif key_l == "disallow" and val:
                rules.disallows.append(val)
        return rules

    def allowed(self, url: str) -> bool:
        path = urlsplit(url).path or "/"
        # Explicit hard blocks we never touch.
        path_l = path.casefold()
        for snip in _BLOCKED_PATH_SNIPPETS:
            if snip in path_l:
                return False
        best_len = -1
        best_allow = True
        for rule in self.disallows:
            if path.startswith(rule) and len(rule) > best_len:
                best_len = len(rule)
                best_allow = False
        for rule in self.allows:
            if path.startswith(rule) and len(rule) > best_len:
                best_len = len(rule)
                best_allow = True
        # Empty disallow list → allow all (default).
        return best_allow


@dataclass
class SitemapUrl:
    loc: str
    lastmod: str | None = None


@dataclass
class RssItem:
    title: str
    link: str
    description: str
    guid: str | None = None
    location: str | None = None
    expiration: str | None = None
    salary_raw: str | None = None
    job_id: str | None = None
    extras: dict[str, str] = field(default_factory=dict)


class PoliteClient:
    """Thin wrapper: ≥ min_interval_s between requests, max_retries=0, stop signals."""

    def __init__(
        self,
        client: RateLimitedClient | None = None,
        *,
        min_interval_s: float = 2.0,
        user_agent: str = _DEFAULT_UA,
    ) -> None:
        self.client = client or RateLimitedClient(
            min_interval_s=min_interval_s,
            max_retries=0,
            timeout_s=90.0,
            user_agent=user_agent,
        )
        self.min_interval_s = min_interval_s
        self.stopped_reason: str | None = None
        self._robots: dict[str, RobotsRules] = {}

    def close(self) -> None:
        self.client.close()

    def fetch_robots(self, origin: str) -> RobotsRules:
        parts = urlsplit(origin)
        host_key = f"{parts.scheme}://{parts.netloc}".lower()
        if host_key in self._robots:
            return self._robots[host_key]
        url = f"{host_key}/robots.txt"
        resp = self.client.get(url, headers={"Accept": "text/plain,*/*"})
        if looks_like_bot_challenge(resp.status_code, resp.text):
            self.stopped_reason = f"robots.txt HTTP {resp.status_code} (challenge)"
            rules = RobotsRules(raw="")
            # Fail closed for this host when challenged.
            rules.disallows.append("/")
            self._robots[host_key] = rules
            return rules
        if resp.status_code == 404:
            rules = RobotsRules(raw="")
        elif resp.status_code != 200:
            self.stopped_reason = f"robots.txt HTTP {resp.status_code}"
            rules = RobotsRules(raw="")
            rules.disallows.append("/")
        else:
            rules = RobotsRules.parse(resp.text)
        self._robots[host_key] = rules
        return rules

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        return self.fetch_robots(origin).allowed(url)

    def get(self, url: str, *, headers: dict[str, str] | None = None) -> HttpResponse | None:
        if self.stopped_reason:
            return None
        if not self.allowed(url):
            logger.info("robots disallow %s", url)
            return None
        try:
            resp = self.client.get(url, headers=headers)
        except Exception as exc:  # noqa: BLE001
            self.stopped_reason = str(exc)
            return None
        if looks_like_bot_challenge(resp.status_code, resp.text):
            self.stopped_reason = f"HTTP {resp.status_code} challenge/rate-limit"
            return None
        return resp

    def stream_bytes(self, url: str, *, headers: dict[str, str] | None = None):
        """Yield response body chunks via underlying httpx client (stream)."""
        if self.stopped_reason:
            return
        if not self.allowed(url):
            return
        # Use httpx stream on the inner client for large feeds.
        inner = self.client._client  # noqa: SLF001 — intentional for streaming
        # Honor RateLimitedClient throttle.
        self.client._throttle()  # noqa: SLF001
        try:
            with inner.stream("GET", url, headers=headers) as resp:
                with self.client._lock:  # noqa: SLF001
                    self.client._request_count += 1
                if looks_like_bot_challenge(resp.status_code, ""):
                    # Read a small prefix for challenge detection.
                    prefix = b""
                    for chunk in resp.iter_bytes():
                        prefix += chunk
                        if len(prefix) > 2000:
                            break
                    text = prefix.decode("utf-8", "replace")
                    if looks_like_bot_challenge(resp.status_code, text):
                        self.stopped_reason = (
                            f"HTTP {resp.status_code} challenge/rate-limit"
                        )
                        return
                    yield prefix
                    for chunk in resp.iter_bytes():
                        yield chunk
                    return
                if resp.status_code != 200:
                    self.stopped_reason = f"HTTP {resp.status_code} streaming {url}"
                    return
                for chunk in resp.iter_bytes():
                    yield chunk
        except Exception as exc:  # noqa: BLE001
            self.stopped_reason = str(exc)


class _StreamBytes:
    """File-like wrapper over an iterator of bytes for ElementTree.iterparse."""

    def __init__(self, chunks: Iterator[bytes]):
        self._chunks = iter(chunks)
        self._buf = b""
        self._eof = False

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        while not self._eof and (size < 0 or len(self._buf) < size):
            try:
                nxt = next(self._chunks)
            except StopIteration:
                self._eof = True
                break
            if not nxt:
                continue
            self._buf += nxt
        if size < 0:
            out, self._buf = self._buf, b""
            return out
        out, self._buf = self._buf[:size], self._buf[size:]
        return out


def iter_sitemap_urls_from_chunks(chunks: Iterator[bytes]) -> Iterator[SitemapUrl]:
    """Stream-parse a urlset sitemap; yields loc/lastmod without loading all XML."""
    stream = _StreamBytes(chunks)
    try:
        for event, elem in iterparse(stream, events=("end",)):
            if local_tag(elem.tag).lower() != "url":
                continue
            loc = None
            lastmod = None
            for child in elem:
                name = local_tag(child.tag).lower()
                if name == "loc" and child.text:
                    loc = child.text.strip()
                elif name == "lastmod" and child.text:
                    lastmod = child.text.strip()
            elem.clear()
            if loc:
                yield SitemapUrl(loc=loc, lastmod=lastmod)
    except Exception as exc:  # noqa: BLE001
        logger.warning("sitemap parse stopped: %s", exc)


def _child_text(parent: Element, names: set[str]) -> str:
    for child in parent:
        if local_tag(child.tag).casefold() in names:
            parts: list[str] = []
            if child.text:
                parts.append(child.text)
            for sub in child:
                if sub.text:
                    parts.append(sub.text)
                if sub.tail:
                    parts.append(sub.tail)
            if child.tail:
                parts.append(child.tail)
            return "".join(parts).strip()
    return ""


def iter_rss_items_from_chunks(chunks: Iterator[bytes]) -> Iterator[RssItem]:
    """Stream-parse RSS 2.0 <item> elements (SuccessFactors job sitemaps)."""
    stream = _StreamBytes(chunks)
    try:
        for event, elem in iterparse(stream, events=("end",)):
            if local_tag(elem.tag).lower() != "item":
                continue
            fields: dict[str, str] = {}
            for child in elem:
                name = local_tag(child.tag)
                # Preserve google base namespace local names like g:location → location
                # ElementTree uses {ns}location form.
                key = name
                text_parts: list[str] = []
                if child.text:
                    text_parts.append(child.text)
                for sub in child:
                    if sub.text:
                        text_parts.append(sub.text)
                    if sub.tail:
                        text_parts.append(sub.tail)
                fields[key] = "".join(text_parts).strip()
            title = fields.get("title") or ""
            link = fields.get("link") or fields.get("guid") or ""
            desc = fields.get("description") or ""
            item = RssItem(
                title=title,
                link=link,
                description=desc,
                guid=fields.get("guid"),
                location=fields.get("location") or None,
                expiration=fields.get("expiration_date") or None,
                salary_raw=fields.get("salary") or None,
                job_id=fields.get("id") or None,
                extras=fields,
            )
            elem.clear()
            if title and link:
                yield item
    except Exception as exc:  # noqa: BLE001
        logger.warning("rss parse stopped: %s", exc)


def has_noindex(html: str) -> bool:
    for rx in (_NOINDEX_META, _NOINDEX_META_ALT):
        match = rx.search(html or "")
        if match and "noindex" in match.group(1).casefold():
            return True
    return False


def extract_json_ld_jobpostings(html: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for match in _JSON_LD.finditer(html or ""):
        raw = (match.group(1) or "").strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        candidates = payload if isinstance(payload, list) else [payload]
        for item in candidates:
            if not isinstance(item, dict):
                continue
            typ = item.get("@type")
            types = typ if isinstance(typ, list) else [typ]
            if any(str(t).casefold() == "jobposting" for t in types if t):
                out.append(item)
            # @graph
            graph = item.get("@graph")
            if isinstance(graph, list):
                for node in graph:
                    if not isinstance(node, dict):
                        continue
                    nt = node.get("@type")
                    ntypes = nt if isinstance(nt, list) else [nt]
                    if any(str(t).casefold() == "jobposting" for t in ntypes if t):
                        out.append(node)
    return out


def _country_from_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        return str(value.get("name") or value.get("@value") or "").strip()
    return str(value).strip()


def locations_from_jobposting(jp: dict[str, Any]) -> tuple[str | None, bool]:
    """Return (location_text, has_canada) from schema.org JobPosting."""
    raw = jp.get("jobLocation")
    places = raw if isinstance(raw, list) else ([raw] if raw else [])
    formatted: list[str] = []
    has_canada = False
    for place in places:
        if not isinstance(place, dict):
            continue
        addr = place.get("address") if isinstance(place.get("address"), dict) else place
        if not isinstance(addr, dict):
            continue
        country = _country_from_value(addr.get("addressCountry"))
        country_u = country.upper()
        if country_u in _CA_COUNTRY or "CANADA" in country_u:
            has_canada = True
        parts = [
            str(addr.get("addressLocality") or "").strip(),
            str(addr.get("addressRegion") or "").strip(),
            country,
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


def extract_microdata_jobposting(html: str) -> dict[str, Any] | None:
    """Best-effort schema.org JobPosting microdata (SuccessFactors HTML)."""
    if "schema.org/JobPosting" not in (html or "") and "JobPosting" not in (html or ""):
        return None
    # Scope to the JobPosting itemtype block when possible.
    block_m = re.search(
        r'itemtype="[^"]*JobPosting[^"]*"([\s\S]{0,20000}?)(?:</div>\s*<div class="jobColumn|</section>|$)',
        html or "",
        re.I,
    )
    block = block_m.group(0) if block_m else (html or "")[:25000]
    props: dict[str, Any] = {"@type": "JobPosting"}

    def _meta(prop: str) -> str | None:
        m = re.search(
            rf'itemprop="{prop}"[^>]*content="([^"]*)"',
            block,
            re.I,
        )
        if m:
            return m.group(1).strip()
        m = re.search(
            rf'itemprop="{prop}"[^>]*>\s*([^<]+)',
            block,
            re.I,
        )
        return m.group(1).strip() if m else None

    title = _meta("title")
    if title:
        props["title"] = title
    date_posted = _meta("datePosted")
    if date_posted:
        props["datePosted"] = date_posted
    desc_m = re.search(
        r'itemprop="description"[^>]*>(.*?)</span>|itemprop="description"[^>]*>(.*?)</div>',
        html or "",
        re.I | re.S,
    )
    if desc_m:
        props["description"] = desc_m.group(1) or desc_m.group(2) or ""
    # Description often in job description container without itemprop on outer.
    if not props.get("description"):
        desc2 = re.search(
            r'data-careersite-propertyid="description"[^>]*>([\s\S]*?)</span>',
            html or "",
            re.I,
        )
        if desc2:
            props["description"] = desc2.group(1)
    addr: dict[str, str] = {}
    for prop in ("addressLocality", "addressRegion", "postalCode", "addressCountry"):
        val = _meta(prop)
        if val:
            addr[prop] = val
    if addr:
        props["jobLocation"] = {"@type": "Place", "address": addr}
    if not props.get("title"):
        return None
    return props


def slug_title_from_url(url: str) -> str:
    """Humanize a job URL slug for track pre-filtering (never invent final titles)."""
    path = unquote(urlsplit(url).path).rstrip("/")
    tail = path.split("/")[-1]
    # Eightfold: {id}-{slug}; Phenom: {id}/{Title-Words}; SF: City-Title-ON/{id}
    if re.fullmatch(r"\d+", tail):
        # TELUS-style: previous segment has title
        parts = path.split("/")
        if len(parts) >= 2:
            tail = parts[-2]
    # Drop leading numeric id-
    tail = re.sub(r"^\d+-", "", tail)
    words = re.split(r"[-_]+", tail)
    # Drop trailing geo tokens commonly appended by Eightfold.
    geo = {
        "canada",
        "ontario",
        "quebec",
        "alberta",
        "british",
        "columbia",
        "vancouver",
        "toronto",
        "montreal",
        "markham",
        "ottawa",
        "calgary",
        "edmonton",
        "united",
        "states",
        "america",
        "india",
        "china",
        "romania",
        "domain",
    }
    cleaned: list[str] = []
    for w in words:
        wl = w.casefold()
        if not w or wl in geo or re.fullmatch(r"[A-Z]{2}", w):
            # keep province codes out of title guess when trailing
            continue
        cleaned.append(w)
    # If we stripped too aggressively, fall back to all non-geo words mid-slug.
    if len(cleaned) < 2:
        cleaned = [w for w in words if w and w.casefold() not in geo]
    title = " ".join(cleaned)
    # Soft normalize common tokens
    title = re.sub(r"\s+", " ", title).strip()
    return title


def slug_matches_tracks(url: str, search_cfg: dict[str, Any]) -> bool:
    """Pre-filter: True when the URL slug looks like a configured engineering track."""
    from jobseek.filters.tracks import match_track

    guess = slug_title_from_url(url)
    if not guess:
        return False
    # Try a few capitalizations.
    candidates = [guess, guess.title(), guess.replace(" Ii", " II").replace(" Iii", " III")]
    for cand in candidates:
        if match_track(cand, search_cfg).matched:
            return True
    # Also try joining without geo-stripped leftovers that left "Software Engineer".
    return False


def canada_in_text(*parts: str | None) -> bool:
    blob = " ".join(p for p in parts if p).casefold()
    if not blob:
        return False
    if "canada" in blob or ", ca" in blob or ",ca" in blob or "/ca/" in blob:
        return True
    if re.search(r"\bcan\b", blob):
        return True
    # Province hints with CA country code patterns in SF titles: (Toronto, ON, CA)
    if re.search(r"\b(on|qc|bc|ab|mb|sk|ns|nb|nl|pe|yt|nt|nu)\s*,\s*ca\b", blob):
        return True
    return False


def canada_in_url(url: str) -> bool:
    return "canada" in (url or "").casefold()


def entry_cache_key(url: str, lastmod: str | None = None, body_hint: str | None = None) -> str:
    base = canonical_job_url(url)
    if lastmod:
        return f"{base}|{lastmod}"
    if body_hint:
        digest = hashlib.sha1(body_hint.encode("utf-8")).hexdigest()[:12]
        return f"{base}|{digest}"
    return base


def canonical_job_url(url: str) -> str:
    parts = urlsplit((url or "").strip())
    # Drop tracking query where safe; keep domain= for Eightfold host routing.
    query = parts.query
    if query and "domain=" in query:
        # keep only domain=
        keep = []
        for piece in query.split("&"):
            if piece.startswith("domain="):
                keep.append(piece)
        query = "&".join(keep)
    else:
        query = ""
    path = parts.path or ""
    return f"{parts.scheme}://{parts.netloc}{path}" + (f"?{query}" if query else "")


def cache_fresh_entry(
    cache: dict[str, dict[str, Any]] | None,
    *,
    url: str,
    lastmod: str | None,
) -> dict[str, Any] | None:
    if not cache:
        return None
    key = canonical_job_url(url)
    path_id = key.rstrip("/").split("/")[-1]
    entry = cache.get(key) or cache.get(path_id)
    if not entry:
        # try ats_job_id keys already in cache
        return None
    if not entry.get("description_complete"):
        return None
    if not (entry.get("description") or "").strip():
        return None
    cached_mod = None
    raw = entry.get("raw_lastmod") or (entry.get("raw_payload") or {}).get("lastmod")
    if isinstance(entry.get("raw_payload"), dict):
        cached_mod = entry["raw_payload"].get("lastmod")
    cached_mod = cached_mod or raw
    if lastmod and cached_mod and str(cached_mod) != str(lastmod):
        return None
    return entry


def description_plain(html_or_text: str | None) -> str:
    return strip_html(html_or_text or "").strip()
