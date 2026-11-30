"""Deterministic job intelligence extraction (Phase 3).

Enriched fields are intended for offline/eval and optional future snapshot
sidecars. They must not silently inflate the Worker bundle size policy.
"""

from jobseek.intelligence.extract import extract_job_intelligence, content_hash

__all__ = ["extract_job_intelligence", "content_hash"]
