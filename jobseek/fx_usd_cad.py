"""Resolve USD→CAD for public dataset exports via Bank of Canada Valet.

Library callers keep ``DEFAULT_USD_TO_CAD`` (1.35) as a deterministic offline
default. Export entry scripts call ``resolve_export_usd_to_cad`` once per run
and pass the rate explicitly so every converted salary and published
``usd_to_cad`` field in a dataset share the same number.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from jobseek.http_client import RateLimitedClient

# Documented offline default — never invent a 1:1 FX rate.
DEFAULT_USD_TO_CAD = 1.35
MIN_SANE_USD_TO_CAD = 1.0
MAX_SANE_USD_TO_CAD = 2.0

BOC_FXUSDCAD_URL = (
    "https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json?recent=10"
)
# Short timeout + small bounded retry for export runs.
_BOC_TIMEOUT_S = 5.0
_BOC_MAX_RETRIES = 2

SOURCE_BANK_OF_CANADA = "bank_of_canada"
SOURCE_PRIOR_SNAPSHOT = "prior_snapshot"
SOURCE_DEFAULT = "default"

logger = logging.getLogger("jobseek.fx_usd_cad")


@dataclass(frozen=True)
class UsdCadRate:
    """Resolved FX used for one export run."""

    rate: float
    source: str
    date: str | None = None  # observation date (YYYY-MM-DD) when known


def validate_usd_to_cad(value: Any) -> float | None:
    """Return a finite USD→CAD rate in ``[1.0, 2.0]``, else ``None``."""
    # bool is a subclass of int; reject so True/False never become 1.0/0.0.
    if isinstance(value, bool) or value is None:
        return None
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(rate):
        return None
    if rate < MIN_SANE_USD_TO_CAD or rate > MAX_SANE_USD_TO_CAD:
        return None
    return rate


def parse_boc_observations(payload: Any) -> UsdCadRate | None:
    """Pick the latest dated valid FXUSDCAD observation (ignore array order)."""
    if not isinstance(payload, dict):
        return None
    observations = payload.get("observations")
    if not isinstance(observations, list):
        return None

    best_date: str | None = None
    best_rate: float | None = None
    for row in observations:
        if not isinstance(row, dict):
            continue
        date = row.get("d")
        if not isinstance(date, str) or not date.strip():
            continue
        cell = row.get("FXUSDCAD")
        raw: Any = None
        if isinstance(cell, dict):
            raw = cell.get("v")
        elif cell is not None:
            raw = cell
        rate = validate_usd_to_cad(raw)
        if rate is None:
            continue
        if best_date is None or date > best_date:
            best_date = date
            best_rate = rate

    if best_date is None or best_rate is None:
        return None
    return UsdCadRate(rate=best_rate, source=SOURCE_BANK_OF_CANADA, date=best_date)


def read_prior_snapshot_rate(path: Path | None) -> UsdCadRate | None:
    """Read and validate ``usd_to_cad`` from a committed API snapshot JSON."""
    if path is None:
        return None
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    rate = validate_usd_to_cad(data.get("usd_to_cad"))
    if rate is None:
        return None
    date = data.get("usd_to_cad_date")
    date_s = date.strip() if isinstance(date, str) and date.strip() else None
    return UsdCadRate(rate=rate, source=SOURCE_PRIOR_SNAPSHOT, date=date_s)


def fetch_boc_usd_to_cad(
    *,
    url: str = BOC_FXUSDCAD_URL,
    timeout_s: float = _BOC_TIMEOUT_S,
    max_retries: int = _BOC_MAX_RETRIES,
    client: RateLimitedClient | None = None,
) -> UsdCadRate | None:
    """HTTP fetch Bank of Canada Valet FXUSDCAD. Returns None on any failure."""
    own_client = client is None
    http = client or RateLimitedClient(
        min_interval_s=0.0,
        max_retries=max(0, int(max_retries)),
        timeout_s=float(timeout_s),
        user_agent="GitHired-jobseek/0.2 (+export usd_to_cad)",
        max_connections=2,
        max_keepalive=1,
    )
    try:
        resp = http.get(url)
        if resp.status_code != 200:
            logger.warning(
                "Bank of Canada FX fetch HTTP %s for %s",
                resp.status_code,
                url,
            )
            return None
        return parse_boc_observations(resp.json())
    except Exception as exc:  # noqa: BLE001 — export must never fail on FX
        logger.warning("Bank of Canada FX fetch failed: %s", exc)
        return None
    finally:
        if own_client:
            http.close()


def resolve_export_usd_to_cad(
    *,
    prior_snapshot_path: Path | None = None,
    fetch: Callable[..., UsdCadRate | None] | None = None,
) -> UsdCadRate:
    """Resolve once per export: BoC → prior snapshot → 1.35. Never raises."""
    fetcher = fetch if fetch is not None else fetch_boc_usd_to_cad
    try:
        boc = fetcher()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Bank of Canada FX resolver raised: %s", exc)
        boc = None
    if boc is not None and validate_usd_to_cad(boc.rate) is not None:
        resolved = UsdCadRate(
            rate=float(boc.rate),
            source=boc.source or SOURCE_BANK_OF_CANADA,
            date=boc.date,
        )
        logger.info(
            "usd_to_cad=%.6f source=%s date=%s",
            resolved.rate,
            resolved.source,
            resolved.date,
        )
        return resolved

    prior = read_prior_snapshot_rate(prior_snapshot_path)
    if prior is not None:
        logger.info(
            "usd_to_cad=%.6f source=%s date=%s",
            prior.rate,
            prior.source,
            prior.date,
        )
        return prior

    fallback = UsdCadRate(
        rate=DEFAULT_USD_TO_CAD,
        source=SOURCE_DEFAULT,
        date=None,
    )
    logger.info(
        "usd_to_cad=%.6f source=%s date=%s",
        fallback.rate,
        fallback.source,
        fallback.date,
    )
    return fallback
