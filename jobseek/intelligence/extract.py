"""Deterministic job intelligence from title/description/technologies.

Treat employer JD text as untrusted data. Never mark a technology as required
solely because it was mentioned. Cache key = content hash of source fields.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any


_REQ_CUE = re.compile(
    r"(?:required|must\s+have|requirements?)[^\n.]{0,80}%s|%s[^\n.]{0,40}(?:required|must\s+have)",
    re.I,
)
_PREF_CUE = re.compile(
    r"(?:preferred|nice\s+to\s+have|bonus|assets?)[^\n.]{0,80}%s|%s[^\n.]{0,40}(?:preferred|nice\s+to\s+have)",
    re.I,
)
_YEARS = re.compile(
    r"(\d{1,2})\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:experience|exp)",
    re.I,
)


def content_hash(*, title: str, description: str, technologies: list[str]) -> str:
    blob = f"{title}|{','.join(technologies)}|{description[:2000]}".encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


_APPLIED_STACK = {
    "llm",
    "langchain",
    "langgraph",
    "rag",
    "mcp",
    "agents",
    "agent orchestration",
    "openai",
    "anthropic",
}


def working_excerpt(excerpt: str) -> str:
    """Prefer role/responsibilities section over leading company boilerplate."""
    if not excerpt:
        return ""
    markers = [
        re.compile(r"the opportunity\s*:", re.I),
        re.compile(r"about the role\b", re.I),
        re.compile(r"about the team\b", re.I),
        re.compile(r"what you.?ll do\b", re.I),
        re.compile(r"what you will do\b", re.I),
        re.compile(r"responsibilities\b", re.I),
        re.compile(r"day-to-day\b", re.I),
    ]
    best = None
    for re_m in markers:
        m = re_m.search(excerpt)
        if m and (best is None or m.start() < best):
            best = m.start()
    if best is not None and best >= 40:
        return excerpt[best:].strip()
    return excerpt.strip()


def extract_job_intelligence(job: dict[str, Any]) -> dict[str, Any]:
    title = str(job.get("title") or "")
    raw = str(job.get("description") or job.get("description_excerpt") or "")
    description = working_excerpt(raw)
    techs = [str(t) for t in (job.get("technologies") or []) if t]
    track = job.get("track")
    t_l = title.lower()
    blob = f"{title} {description}".lower()

    if re.search(r"forward[\s-]?deployed", t_l):
        family, sub = "forward_deployed", "fde"
    elif re.search(r"applied\s+ai|ai\s+engineer", t_l) and not re.search(
        r"machine\s+learning|ml\s+engineer", t_l
    ):
        family, sub = "ai_engineering", "applied_ai"
    elif re.search(r"machine\s+learning|ml\s+engineer|research", t_l):
        family, sub = "ml_engineering", "research_or_classic_ml"
    elif re.search(r"data\s+platform|lakehouse", t_l):
        family, sub = "data_engineering", "data_platform"
    elif re.search(r"data\s+engineer|\betl\b", t_l):
        family, sub = "data_engineering", "data_engineer"
    elif re.search(r"(?<!\bdata\s)platform\s+engineer|sre|devops", t_l):
        family, sub = "platform_engineering", "platform"
    else:
        family, sub = (str(track) if track else None), None

    research = bool(re.search(r"\bresearch\b|\btrain(?:ing)?\s+models?\b|\bphd\b", blob))
    applied = bool(
        re.search(
            r"\bproduction\b|\bdeploy\b|\bcustomers?\b|\brag\b|\bforward[\s-]?deployed\b|\bapplied\s+ai\b",
            blob,
        )
    )
    if research and applied:
        orientation = "mixed"
    elif research:
        orientation = "research"
    elif applied:
        orientation = "engineering"
    else:
        orientation = "unknown"

    required: list[str] = []
    preferred: list[str] = []
    optional: list[str] = []
    evidence: list[str] = []
    elevate_ai = bool(
        sub in {"applied_ai", "fde"}
        or re.search(
            r"applied\s+ai|agentic\s+systems?|build(?:ing)?\s+ai\s+agents?|ai\s+agents?\s+that",
            f"{title} {description}",
            re.I,
        )
    )
    for tech in techs:
        esc = re.escape(tech.lower())
        if re.search(
            rf"(?:required|must\s+have|requirements?)[^\n.]{{0,80}}{esc}|{esc}[^\n.]{{0,40}}(?:required|must\s+have)",
            description,
            re.I,
        ):
            required.append(tech)
            evidence.append(f"required_cue:{tech}")
        elif re.search(
            rf"(?:preferred|nice\s+to\s+have|bonus)[^\n.]{{0,80}}{esc}|{esc}[^\n.]{{0,40}}(?:preferred|nice\s+to\s+have)",
            description,
            re.I,
        ):
            preferred.append(tech)
            evidence.append(f"preferred_cue:{tech}")
        elif elevate_ai and tech.lower().strip() in _APPLIED_STACK:
            preferred.append(tech)
            evidence.append(f"title_stack_preferred:{tech}")
        else:
            optional.append(tech)

    years = None
    m = _YEARS.search(description) or _YEARS.search(raw)
    if m:
        n = int(m.group(1))
        if 0 <= n <= 50:
            years = n

    applied_cue = bool(
        re.search(
            r"applied\s+ai|agentic\s+systems?|build(?:ing)?\s+ai\s+agents?|ai\s+agents?\s+that|"
            r"\brag\b|langchain|langgraph|\bllm(?:s)?\b|\bmcp\b|copilot",
            blob,
            re.I,
        )
    )
    themes: list[str] = []
    if applied_cue or sub == "applied_ai":
        themes.append("applied_ai")
    if family == "data_engineering" or re.search(
        r"data\s+pipelines?|\betl\b|lakehouse|spark|airflow|\bdbt\b", blob, re.I
    ):
        themes.append("data_engineering")
    if family == "forward_deployed" or re.search(r"forward[\s-]?deployed|work directly with", blob, re.I):
        themes.append("forward_deployed")
    if sub == "research_or_classic_ml" or re.search(
        r"train(?:ing)?\s+models?|model\s+training|\bresearch\b|deep\s+learning", blob, re.I
    ):
        themes.append("research_ml")

    return {
        "content_hash": content_hash(title=title, description=raw, technologies=techs),
        "role_family": family,
        "role_subfamily": sub,
        "engineering_vs_research": orientation,
        "customer_facing": bool(
            re.search(
                r"forward[\s-]?deployed|customer[\s-]facing|client[\s-]facing|"
                r"\bcustomers?\b|\bstakeholders?\b|\bpartners?\b",
                blob,
            )
        ),
        "required_technologies": required,
        "preferred_technologies": preferred,
        "optional_technologies": optional,
        "mentioned_technologies": techs,
        "scored_technologies": required + preferred,
        "responsibility_themes": themes,
        "working_excerpt": description[:900],
        "experience_years_min": years,
        "evidence": evidence,
        "provenance": "deterministic_extract_v1",
        "untrusted_source": True,
    }
