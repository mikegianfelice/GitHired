"""Persist/restore helpers for the Actions jobseek SQLite state cache.

Runs restore a prior ``data/jobseek.db`` via ``actions/cache`` so discover/enrich
reuse descriptions within the Workday TTL instead of starting empty every day.

Safety:
- Missing or corrupt DBs fall back to a fresh file (today's behaviour).
- ``JOBSEEK_STATE_CACHE_VERSION`` mismatch invalidates the cache.
- Callers must still respect ``listing_complete`` before marking removals.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

# Bump when the on-disk DB layout is no longer safely reusable across runs
# (incompatible migrations / semantic changes to first_seen etc.).
JOBSEEK_STATE_CACHE_VERSION = 1

VERSION_FILENAME = ".jobseek_state_version"
DEFAULT_DB_REL = Path("data") / "jobseek.db"

_REQUIRED_TABLES = frozenset({"jobs", "companies", "runs"})


def version_path_for(db_path: Path) -> Path:
    return db_path.parent / VERSION_FILENAME


def sidecar_paths(db_path: Path) -> list[Path]:
    """WAL/SHM siblings that may accompany an unclean shutdown."""
    return [Path(f"{db_path}-wal"), Path(f"{db_path}-shm")]


def read_version_file(path: Path) -> int | None:
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8").strip().splitlines()[0].strip()
        return int(text)
    except (OSError, ValueError, IndexError):
        return None


def write_version_file(path: Path, version: int = JOBSEEK_STATE_CACHE_VERSION) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{int(version)}\n", encoding="utf-8")


def discard_db(db_path: Path) -> list[str]:
    """Remove DB + sidecars + version stamp. Returns removed path strings."""
    removed: list[str] = []
    for path in [db_path, *sidecar_paths(db_path), version_path_for(db_path)]:
        try:
            if path.is_file() or path.is_symlink():
                path.unlink()
                removed.append(str(path))
        except OSError:
            pass
    return removed


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(r[0]) for r in rows}


def integrity_ok(db_path: Path) -> tuple[bool, str]:
    """Run ``PRAGMA integrity_check``; return (ok, detail)."""
    if not db_path.is_file():
        return True, "missing"
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30.0)
    except sqlite3.Error as exc:
        return False, f"open_failed:{exc}"
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        detail = str(row[0]) if row else "empty"
        return detail.lower() == "ok", detail
    except sqlite3.Error as exc:
        return False, f"integrity_error:{exc}"
    finally:
        conn.close()


def schema_ok(db_path: Path) -> tuple[bool, str]:
    """Confirm required tables exist (post-migration shape is handled by Database)."""
    if not db_path.is_file():
        return True, "missing"
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30.0)
    except sqlite3.Error as exc:
        return False, f"open_failed:{exc}"
    try:
        tables = _table_names(conn)
        missing = sorted(_REQUIRED_TABLES - tables)
        if missing:
            return False, f"missing_tables:{','.join(missing)}"
        # first_seen/last_seen must exist for max-age / discovered_today semantics.
        cols = {
            r[1]
            for r in conn.execute("PRAGMA table_info(jobs)").fetchall()
        }
        for col in ("first_seen", "last_seen", "description_complete", "enrichment_status"):
            if col not in cols:
                return False, f"missing_column:jobs.{col}"
        return True, "ok"
    except sqlite3.Error as exc:
        return False, f"schema_error:{exc}"
    finally:
        conn.close()


def validate_restored_state(
    db_path: Path,
    *,
    expected_version: int = JOBSEEK_STATE_CACHE_VERSION,
) -> dict[str, Any]:
    """Validate a restored DB; discard and report when unusable.

    Returns a JSON-serialisable summary. ``ok`` is True when either the DB is
    usable or absent (fresh start). ``discarded`` lists paths removed on failure.
    """
    db_path = Path(db_path)
    version_file = version_path_for(db_path)
    summary: dict[str, Any] = {
        "ok": True,
        "db_path": str(db_path),
        "db_exists": db_path.is_file(),
        "expected_version": expected_version,
        "found_version": read_version_file(version_file),
        "action": "fresh",
        "discarded": [],
        "detail": "",
    }

    if not db_path.is_file():
        # Clean stray sidecars / stale version stamps.
        summary["discarded"] = discard_db(db_path)
        summary["action"] = "fresh"
        summary["detail"] = "no_db"
        return summary

    found = summary["found_version"]
    if found is None or int(found) != int(expected_version):
        summary["ok"] = True  # recoverable by discarding
        summary["action"] = "invalidated_version"
        summary["detail"] = f"version_mismatch found={found} expected={expected_version}"
        summary["discarded"] = discard_db(db_path)
        return summary

    ok_int, int_detail = integrity_ok(db_path)
    if not ok_int:
        summary["ok"] = True
        summary["action"] = "invalidated_integrity"
        summary["detail"] = int_detail
        summary["discarded"] = discard_db(db_path)
        return summary

    ok_schema, schema_detail = schema_ok(db_path)
    if not ok_schema:
        summary["ok"] = True
        summary["action"] = "invalidated_schema"
        summary["detail"] = schema_detail
        summary["discarded"] = discard_db(db_path)
        return summary

    summary["action"] = "restored"
    summary["detail"] = "ok"
    return summary


def prepare_state_for_cache(
    db_path: Path,
    *,
    version: int = JOBSEEK_STATE_CACHE_VERSION,
) -> dict[str, Any]:
    """Checkpoint WAL and write the version stamp before ``actions/cache/save``."""
    db_path = Path(db_path)
    summary: dict[str, Any] = {
        "ok": False,
        "db_path": str(db_path),
        "db_exists": db_path.is_file(),
        "version": version,
        "checkpoint": None,
        "detail": "",
    }
    if not db_path.is_file():
        summary["detail"] = "no_db"
        # Still write version so an empty restore is distinguishable next time.
        write_version_file(version_path_for(db_path), version)
        summary["ok"] = True
        return summary

    try:
        conn = sqlite3.connect(str(db_path), timeout=60.0)
        try:
            # Merge WAL into the main file so cache paths need only the .db.
            row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            summary["checkpoint"] = list(row) if row else None
        finally:
            conn.close()
    except sqlite3.Error as exc:
        summary["detail"] = f"checkpoint_failed:{exc}"
        return summary

    write_version_file(version_path_for(db_path), version)
    # Drop empty sidecars if checkpoint succeeded.
    for side in sidecar_paths(db_path):
        try:
            if side.is_file() and side.stat().st_size == 0:
                side.unlink()
        except OSError:
            pass

    ok_int, int_detail = integrity_ok(db_path)
    if not ok_int:
        summary["detail"] = f"post_checkpoint_integrity:{int_detail}"
        return summary

    summary["ok"] = True
    summary["detail"] = "ready"
    return summary
