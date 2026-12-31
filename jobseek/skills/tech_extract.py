"""Deterministic technology extraction from job text.

Used by the public shortlist export and API snapshot. Extracts skill *labels*
only — never returns description text. No LLM dependency.

Design rules:
- Match explicit technology mentions (case-insensitive unless a pattern says otherwise).
- Do not treat a platform mention as proof of every related skill
  (e.g. Snowflake ≠ SQL, Databricks ≠ Spark/SQL, AWS ≠ Terraform).
- Skip negated / explicitly-excluded mentions when detectable.
- Prefer precision over recall for short English words (Go, MCP, TF).
- Strip obvious recruiter placeholders before matching (do not mutate stored text).

Canonical labels, aliases, and patterns live in
``jobseek/data/skill_vocabulary.json`` (shared with the website CV parser via
generated ``site/skill-vocabulary.js``).
"""

from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
# Affirm-style recruiter template noise — extraction only, never persisted.
_PLACEHOLDER = re.compile(
    r"\[(?:INSERT|PLACEHOLDER|TODO|TBD|RECRUITER)[^\]]*\]",
    re.I,
)

_VOCAB_PATH = Path(__file__).resolve().parents[1] / "data" / "skill_vocabulary.json"


@lru_cache(maxsize=1)
def _load_vocab() -> dict[str, Any]:
    return json.loads(_VOCAB_PATH.read_text(encoding="utf-8"))


class _MultiPattern:
    """Thin wrapper so callers can ``finditer`` across flag-variants."""

    __slots__ = ("_patterns",)

    def __init__(self, patterns: list[re.Pattern[str]]) -> None:
        self._patterns = patterns

    def finditer(self, blob: str):
        seen_spans: set[tuple[int, int]] = set()
        for pat in self._patterns:
            for m in pat.finditer(blob):
                span = m.span()
                if span in seen_spans:
                    continue
                seen_spans.add(span)
                yield m


def _compile_patterns(
    skills: list[dict[str, Any]],
) -> list[tuple[str, _MultiPattern]]:
    compiled: list[tuple[str, _MultiPattern]] = []
    for skill in skills:
        label = skill["canonical"]
        # Patterns with different flags cannot share one compiled OR-group when
        # case-sensitivity differs — compile separately and OR at match time.
        casefold_parts: list[str] = []
        sensitive_parts: list[str] = []
        for pat in skill.get("patterns") or []:
            regex = pat["regex"]
            flags = pat.get("flags") or ""
            if "i" in flags:
                casefold_parts.append(f"(?:{regex})")
            else:
                sensitive_parts.append(f"(?:{regex})")
        patterns: list[re.Pattern[str]] = []
        if casefold_parts:
            patterns.append(re.compile("|".join(casefold_parts), re.I))
        if sensitive_parts:
            patterns.append(re.compile("|".join(sensitive_parts)))
        if not patterns:
            continue
        compiled.append((label, _MultiPattern(patterns)))
    return compiled


@lru_cache(maxsize=1)
def _tech_patterns() -> list[tuple[str, _MultiPattern]]:
    return _compile_patterns(list(_load_vocab()["skills"]))

@lru_cache(maxsize=1)
def _skill_aliases() -> dict[str, str]:
    """Map normalized alias / canonical forms → canonical label."""
    aliases: dict[str, str] = {}
    for skill in _load_vocab()["skills"]:
        label = skill["canonical"]
        forms = {label, *(skill.get("aliases") or [])}
        for form in forms:
            folded = form.casefold().replace("_", " ")
            spaced = re.sub(r"[\-/]+", " ", folded)
            spaced = re.sub(r"\s+", " ", spaced).strip()
            compact = re.sub(r"[\s\-/]+", "", folded)
            for candidate in (folded, spaced, compact, folded.replace("-", "")):
                if candidate:
                    aliases[candidate] = label
    return aliases


@lru_cache(maxsize=1)
def _related() -> dict[str, frozenset[str]]:
    raw = _load_vocab().get("related") or {}
    return {k: frozenset(v) for k, v in raw.items()}


@lru_cache(maxsize=1)
def _job_expand() -> dict[str, frozenset[str]]:
    raw = _load_vocab().get("job_expand") or {}
    return {k: frozenset(v) for k, v in raw.items()}


# Exact-match related hits (profile skill → job skill). Conservative:
# compound skills may imply parents; broad skills do NOT imply specifics.
# Kept as module-level names for any external imports / tests.
def _RELATED() -> dict[str, frozenset[str]]:
    return _related()


def _JOB_EXPAND() -> dict[str, frozenset[str]]:
    return _job_expand()


_NEGATION_BEFORE = re.compile(
    r"(?:"
    r"\bno\b|"
    r"\bwithout\b|"
    r"\bnor\b|"
    r"\bneither\b|"
    r"does\s+not\s+require|"
    r"do\s+not\s+require|"
    r"don'?t\s+require|"
    r"not\s+(?:be\s+)?required|"
    r"not\s+needed|"
    r"excluding|"
    r"except(?:\s+for)?"
    r")[\w\s,/\-+.&]{0,48}$",
    re.I,
)

_NEGATION_AFTER = re.compile(
    r"^\s*(?:experience\s+|knowledge\s+|skills?\s+)?"
    r"(?:is\s+|are\s+|was\s+|were\s+)?"
    r"(?:not|never)\s+(?:required|needed|necessary|expected|a\s+must)",
    re.I,
)


def plain_text(*texts: str | None) -> str:
    """Join fragments and strip HTML to a single whitespace-normalized string."""
    blob = " ".join(t for t in texts if t)
    if not blob:
        return ""
    plain = _TAG.sub(" ", html.unescape(blob))
    plain = _PLACEHOLDER.sub(" ", plain)
    return _WS.sub(" ", plain).strip()


def normalize_skill_label(skill: str | None) -> str:
    """Canonicalize a skill string for comparison."""
    raw = str(skill or "").strip()
    if not raw:
        return ""
    folded = raw.casefold().replace("_", " ")
    spaced = re.sub(r"[\-/]+", " ", folded)
    spaced = re.sub(r"\s+", " ", spaced).strip()
    compact = re.sub(r"[\s\-/]+", "", folded)
    aliases = _skill_aliases()
    for candidate in (folded, spaced, compact, folded.replace("-", "")):
        if candidate in aliases:
            return aliases[candidate]
    # Preserve known canonical casing from the vocabulary.
    for skill_def in _load_vocab()["skills"]:
        label = skill_def["canonical"]
        lab = label.casefold()
        if lab == folded or lab == spaced or re.sub(r"[\s\-/]+", "", lab) == compact:
            return label
    return raw


def skill_category(skill: str | None) -> str | None:
    """Return vocabulary category for a skill (e.g. technology / practice), or None."""
    label = normalize_skill_label(skill)
    if not label:
        return None
    for skill_def in _load_vocab()["skills"]:
        if skill_def["canonical"] == label:
            return skill_def.get("category") or "technology"
    return None


def _sentence_bounds(blob: str, pos: int) -> tuple[int, int]:
    """Return [start, end) of the sentence containing ``pos``."""
    start = pos
    while start > 0 and blob[start - 1] not in ".!?\n":
        start -= 1
    end = pos
    while end < len(blob) and blob[end] not in ".!?\n":
        end += 1
    return start, end


def _is_negated(blob: str, start: int, end: int) -> bool:
    sent_start, sent_end = _sentence_bounds(blob, start)
    sentence = blob[sent_start:sent_end]
    local = start - sent_start
    before = sentence[:local]
    after = sentence[local + (end - start) :]
    if len(before) > 48:
        before = before[-48:]
    if _NEGATION_BEFORE.search(before):
        return True
    if _NEGATION_AFTER.match(after):
        return True
    return False


def extract_technologies(*texts: str | None) -> list[str]:
    """Return ordered unique technology labels evidenced in the given texts.

    Pass title, location, and full description. Empty / missing description is
    fine — extraction simply has less evidence (no fabricated tags).
    """
    blob = plain_text(*texts)
    if not blob:
        return []

    found: list[str] = []
    seen: set[str] = set()
    for label, pattern in _tech_patterns():
        matched = False
        for m in pattern.finditer(blob):
            if _is_negated(blob, m.start(), m.end()):
                continue
            matched = True
            break
        if matched and label not in seen:
            seen.add(label)
            found.append(label)

    # PySpark implies Python + Spark for export (explicit compound skill).
    if "PySpark" in seen:
        for extra in ("Python", "Spark"):
            if extra not in seen:
                seen.add(extra)
                found.append(extra)

    return found


def skills_overlap(
    profile_skills: Iterable[str],
    job_skills: Iterable[str],
) -> tuple[list[str], list[str]]:
    """Compare profile skills to job skills.

    Returns (matched, unconfirmed). Unconfirmed means the listing did not
    evidence the skill — not a confirmed gap.

    Exact matches only (plus conservative one-hop related). Profile SQL does
    not count as an exact PostgreSQL match.
    """
    job_norm = {normalize_skill_label(s) for s in job_skills if normalize_skill_label(s)}
    expanded = set(job_norm)
    job_expand = _job_expand()
    for js in list(job_norm):
        expanded |= job_expand.get(js, frozenset())

    related_map = _related()
    matched: list[str] = []
    unconfirmed: list[str] = []
    seen_m: set[str] = set()
    for raw in profile_skills:
        skill = normalize_skill_label(raw)
        if not skill:
            continue
        related = related_map.get(skill, frozenset())
        hit = skill in expanded or bool(related & expanded)
        if hit:
            if skill not in seen_m:
                seen_m.add(skill)
                matched.append(skill)
        else:
            unconfirmed.append(skill)
    return matched, unconfirmed


def known_skill_labels() -> list[str]:
    """Canonical labels recognized by the extractor (for tests/docs)."""
    return [skill["canonical"] for skill in _load_vocab()["skills"]]


def vocabulary_path() -> Path:
    """Path to the shared skill vocabulary JSON."""
    return _VOCAB_PATH
