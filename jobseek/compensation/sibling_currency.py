"""Evidence-based CAD/USD reconciliation for bilingual / twin requisitions.

Rule (Hopper AI Trust case):
When a Canada-facing posting carries structured USD base pay, and a sibling
posting at the same company shares the same English title stem and the same
numeric base band while publishing CAD, relabel the USD twin to CAD.

Do not invent CAD without sibling (or prose) evidence. Documented in tests.
"""

from __future__ import annotations

import re
from typing import Any


_EN_TITLE = re.compile(r"(?://\s*)?([A-Za-z][^/]{8,})$")


def english_title_stem(title: str) -> str:
    t = (title or "").strip()
    if "//" in t:
        m = _EN_TITLE.search(t)
        if m:
            t = m.group(1).strip()
    return re.sub(r"\s+", " ", t).casefold()


def _band(job: dict[str, Any]) -> tuple[float | None, float | None]:
    try:
        lo = float(job["salary_min"]) if job.get("salary_min") is not None else None
    except (TypeError, ValueError):
        lo = None
    try:
        hi = float(job["salary_max"]) if job.get("salary_max") is not None else None
    except (TypeError, ValueError):
        hi = None
    return lo, hi


def _canada_facing(job: dict[str, Any]) -> bool:
    loc = f"{job.get('location') or ''} {job.get('province') or ''}".casefold()
    scope = str(job.get("remote_scope") or "").casefold()
    if scope in {"canada", "province", "local", "unspecified"}:
        return True
    return "canada" in loc or "montr" in loc or (job.get("province") or "") in {"ON", "QC", "BC", "AB"}


def reconcile_sibling_currency(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a shallow-copied job list with evidenced USD→CAD sibling relabels."""
    by_key: dict[tuple[str, str, float | None, float | None], list[dict[str, Any]]] = {}
    for j in jobs:
        company = str(j.get("company") or "").casefold()
        stem = english_title_stem(str(j.get("title") or ""))
        lo, hi = _band(j)
        if not company or not stem or hi is None:
            continue
        by_key.setdefault((company, stem, lo, hi), []).append(j)

    cad_keys = set()
    for key, group in by_key.items():
        if any(str(g.get("salary_currency") or "").upper() == "CAD" for g in group):
            cad_keys.add(key)

    out: list[dict[str, Any]] = []
    for j in jobs:
        company = str(j.get("company") or "").casefold()
        stem = english_title_stem(str(j.get("title") or ""))
        lo, hi = _band(j)
        key = (company, stem, lo, hi)
        cur = str(j.get("salary_currency") or "").upper()
        if (
            cur == "USD"
            and _canada_facing(j)
            and key in cad_keys
            and hi is not None
        ):
            nj = dict(j)
            nj["salary_currency"] = "CAD"
            # Numeric band was already CAD-denominated (mislabeled USD). Drop any
            # prior FX-inflated salary_max_cad and use the evidenced CAD band.
            if hi is not None:
                nj["salary_max_cad"] = hi
            if lo is not None and nj.get("salary_min_cad") is not None:
                nj["salary_min_cad"] = lo
            note = str(nj.get("compensation_note") or "")
            sibling_note = (
                "salary_currency relabeled USD→CAD via same-company sibling "
                "with identical English title stem and base band publishing CAD"
            )
            nj["compensation_note"] = f"{note}; {sibling_note}".strip("; ")
            out.append(nj)
        else:
            out.append(j)
    return out
