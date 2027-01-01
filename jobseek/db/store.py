"""SQLite persistence for discovery, scores, applications, companies, and runs."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from jobseek.db.schema import (
    COMPANY_COLUMN_MIGRATIONS,
    JOB_COLUMN_MIGRATIONS,
    SCORE_COLUMN_MIGRATIONS,
    SCHEMA_SQL,
)
from jobseek.filters.tracks import department_from_raw_payload
from jobseek.identity import JobIdentity, normalize_text
from jobseek.models import RawJob


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hash_text(text: str | None) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def _job_department(job: RawJob) -> str | None:
    """Prefer an explicit RawJob.department, else extract from ATS payload."""
    explicit = (job.department or "").strip()
    if explicit:
        return explicit
    return department_from_raw_payload(job.raw_payload)


# Sources whose list APIs often omit full descriptions — need the enrich stage.
_ENRICH_REQUIRED_ATS = frozenset(
    {"workday", "smartrecruiters", "workable", "rippling", "paradox"}
)


def enrichment_status_for_job(
    *,
    ats_provider: str | None,
    description_complete: bool,
    previous_status: str | None = None,
) -> str:
    """Derive enrichment_status for an upserted job."""
    if description_complete:
        return "complete"
    ats = (ats_provider or "").strip().lower()
    if ats in _ENRICH_REQUIRED_ATS:
        prev = (previous_status or "").strip().lower()
        if prev in ("processing", "failed", "stale"):
            return prev
        return "pending"
    # List APIs that already ship full bodies (Greenhouse/Lever/Ashby/…).
    return "complete" if description_complete else "pending"


class Database:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False allows bounded concurrent discover workers to
        # share this handle under self._write_lock (writes only).
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=60.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.executescript(SCHEMA_SQL)
        self._migrate()
        self._conn.commit()
        import threading

        self._write_lock = threading.RLock()

    def _migrate(self) -> None:
        cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(job_scores)").fetchall()
        }
        if "score_kind" not in cols:
            self._conn.execute(
                "ALTER TABLE job_scores ADD COLUMN score_kind TEXT NOT NULL DEFAULT 'deterministic'"
            )
        for col_name, sql in SCORE_COLUMN_MIGRATIONS:
            if col_name not in cols:
                self._conn.execute(sql)
        job_cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(jobs)").fetchall()
        }
        for col_name, sql in JOB_COLUMN_MIGRATIONS:
            if col_name not in job_cols:
                self._conn.execute(sql)
        company_cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(companies)").fetchall()
        }
        for col_name, sql in COMPANY_COLUMN_MIGRATIONS:
            if col_name not in company_cols:
                self._conn.execute(sql)
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_companies_domain ON companies(domain)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_source_company ON jobs(source, company)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_last_seen ON jobs(last_seen)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_job_scores_fingerprint ON job_scores(config_fingerprint)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_enrichment "
            "ON jobs(enrichment_status, ats_provider, enrich_lease_until)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_enrich_claim "
            "ON jobs(enrichment_status, enrich_priority DESC, enrich_next_retry_at)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_rank_complete "
            "ON jobs(description_complete, removed_at, status)"
        )
        # Backfill enrichment_status from description_complete for upgraded DBs.
        if "enrichment_status" in {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(jobs)").fetchall()
        }:
            self._conn.execute(
                """
                UPDATE jobs SET enrichment_status = 'complete'
                WHERE description_complete = 1
                  AND (enrichment_status IS NULL OR enrichment_status = 'pending')
                """
            )
            self._conn.execute(
                """
                UPDATE jobs SET enrichment_status = 'complete'
                WHERE ats_provider IS NOT NULL
                  AND LOWER(ats_provider) != 'workday'
                  AND description_complete = 1
                """
            )

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def store_raw(
        self,
        *,
        source: str,
        request_key: str,
        status_code: int | None,
        body: str | Any,
    ) -> None:
        if not isinstance(body, str):
            body = json.dumps(body, ensure_ascii=False)
        with self.transaction():
            # Same source+key in the same UTC second (batch failures / retries) must not crash.
            self._conn.execute(
                """
                INSERT OR REPLACE INTO raw_responses
                    (source, request_key, fetched_at, status_code, body)
                VALUES (?, ?, ?, ?, ?)
                """,
                (source, request_key, _utcnow(), status_code, body),
            )

    def find_existing_job_id(self, identity: JobIdentity) -> int | None:
        """Locate an existing row for this posting.

        Prefer ATS id / URL / canonical_key. Never collapse distinct ATS
        postings that share company+title (multi-geo twins) via the soft
        company_norm+title_norm fallback — that produced Canada false positives.
        """
        cur = self._conn.cursor()
        if identity.ats_provider and identity.ats_job_id:
            row = cur.execute(
                """
                SELECT id FROM jobs
                WHERE ats_provider = ? AND ats_job_id = ?
                LIMIT 1
                """,
                (identity.ats_provider, identity.ats_job_id),
            ).fetchone()
            if row:
                return int(row["id"])
        # Cross-provider requisition match (e.g. Intact Workday → Paradox career
        # site) — same employer + stable req id must not create duplicates.
        if identity.ats_job_id and identity.company_norm:
            row = cur.execute(
                """
                SELECT id FROM jobs
                WHERE company_norm = ? AND ats_job_id = ?
                LIMIT 1
                """,
                (identity.company_norm, identity.ats_job_id),
            ).fetchone()
            if row:
                return int(row["id"])
        if identity.url:
            row = cur.execute(
                "SELECT id FROM jobs WHERE url = ? LIMIT 1", (identity.url,)
            ).fetchone()
            if row:
                return int(row["id"])
        row = cur.execute(
            "SELECT id FROM jobs WHERE canonical_key = ? LIMIT 1",
            (identity.canonical_key,),
        ).fetchone()
        if row:
            return int(row["id"])
        # Soft company+title match only when the incoming posting has no ATS id
        # (portal scrapes / RSS). Distinct ATS jobs with the same title must not merge.
        if not identity.ats_job_id:
            row = cur.execute(
                """
                SELECT id FROM jobs
                WHERE company_norm = ? AND title_norm = ?
                  AND (ats_job_id IS NULL OR ats_job_id = '')
                LIMIT 1
                """,
                (identity.company_norm, identity.title_norm),
            ).fetchone()
            if row:
                return int(row["id"])
        return None

    def upsert_job(self, job: RawJob, *, seen_at: str | None = None) -> tuple[int, bool]:
        """Insert or update a job. Returns (job_id, is_new).

        Never replaces a complete description with an incomplete listing stub.

        Lookup and write happen inside the same write-locked transaction so
        concurrent discover workers cannot both insert the same canonical_key.
        IntegrityError on UNIQUE is treated as a lost race and converted to UPDATE.
        """
        identity = JobIdentity.from_fields(
            company=job.company,
            title=job.title,
            url=job.url,
            ats_provider=job.ats_provider,
            ats_job_id=job.ats_job_id,
        )
        now = seen_at or _utcnow()
        incoming_desc = job.description if job.description not in (None, "") else None
        incoming_complete = bool(job.description_complete and incoming_desc)
        # Greenhouse/Lever/Ashby/… list APIs embed the full JD; Workday lists do not.
        ats_for_complete = (identity.ats_provider or job.source or "").strip().lower()
        if (
            not incoming_complete
            and incoming_desc
            and ats_for_complete not in _ENRICH_REQUIRED_ATS
        ):
            incoming_complete = True
        # Ranking requires a non-null description; title is a last-resort stub only.
        stub_desc = incoming_desc or job.title

        with self.transaction():
            # Lookup + write under the same write lock so concurrent discover
            # workers cannot both decide "missing" and race on INSERT.
            existing_id = self.find_existing_job_id(identity)
            if existing_id is None:
                desc = stub_desc
                desc_hash = _hash_text(desc)
                fetched_at = (
                    job.description_fetched_at or now if incoming_complete else None
                )
                # INSERT OR IGNORE: if another worker won the race on
                # canonical_key, rowcount==0 and we fall through to UPDATE.
                enrich_status = enrichment_status_for_job(
                    ats_provider=identity.ats_provider,
                    description_complete=incoming_complete,
                )
                cur = self._conn.execute(
                    """
                    INSERT OR IGNORE INTO jobs (
                        canonical_key, ats_provider, ats_job_id, company, title,
                        location_raw, url, apply_url, description, description_hash,
                        salary_raw, salary_min, salary_max, salary_currency,
                        source, posted_date, first_seen, last_seen, removed_at, status,
                        company_norm, title_norm, description_complete, description_fetched_at,
                        enrichment_status, department
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'new', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identity.canonical_key,
                        identity.ats_provider,
                        identity.ats_job_id,
                        job.company,
                        job.title,
                        job.location_raw,
                        identity.url,
                        job.apply_url,
                        desc,
                        desc_hash,
                        job.salary_raw,
                        job.salary_min,
                        job.salary_max,
                        job.salary_currency,
                        job.source,
                        job.posted_date,
                        now,
                        now,
                        identity.company_norm,
                        identity.title_norm,
                        1 if incoming_complete else 0,
                        fetched_at,
                        enrich_status,
                        _job_department(job),
                    ),
                )
                if cur.rowcount == 1:
                    new_id = int(cur.lastrowid)
                    self._stamp_workday_enrich_priority(
                        new_id,
                        job=job,
                        description_complete=incoming_complete,
                    )
                    return new_id, True
                existing_id = self.find_existing_job_id(identity)
                if existing_id is None:
                    row = self._conn.execute(
                        "SELECT id FROM jobs WHERE canonical_key = ? LIMIT 1",
                        (identity.canonical_key,),
                    ).fetchone()
                    if row is None:
                        raise RuntimeError(
                            f"upsert_job: INSERT OR IGNORE conflict for "
                            f"{identity.canonical_key!r} but row not found"
                        )
                    existing_id = int(row["id"])

            updated_id = self._update_existing_job(
                existing_id,
                job=job,
                identity=identity,
                now=now,
                incoming_complete=incoming_complete,
                incoming_desc=incoming_desc,
                stub_desc=stub_desc,
            )
            self._stamp_workday_enrich_priority(
                updated_id,
                job=job,
                description_complete=incoming_complete,
            )
            return updated_id, False

    def _stamp_workday_enrich_priority(
        self,
        job_id: int,
        *,
        job: RawJob,
        description_complete: bool,
    ) -> None:
        """Recalculate enrich_priority for newly listed Workday rows (listing metadata).

        Keeps Intact-class title+Canada matches from sitting at the default 0
        priority until the next full prioritize_enrichment scan.
        """
        ats = (job.ats_provider or job.source or "").strip().lower()
        if ats != "workday":
            return
        try:
            from jobseek.config_loader import load_profile, load_search
            from jobseek.enrich_priority import (
                compute_enrich_priority,
                priority_fingerprint,
            )

            search = load_search()
            profile = load_profile()
            row = {
                "company": job.company,
                "title": job.title,
                "location_raw": job.location_raw,
                "salary_raw": job.salary_raw,
                "salary_min": job.salary_min,
                "salary_max": job.salary_max,
                "posted_date": job.posted_date,
                "description_complete": 1 if description_complete else 0,
                "ats_provider": "workday",
            }
            pri = compute_enrich_priority(row, search, profile)
            fp = priority_fingerprint(search, profile)
            self._conn.execute(
                """
                UPDATE jobs SET enrich_priority = ?, enrich_priority_fp = ?
                WHERE id = ?
                """,
                (int(pri), fp, int(job_id)),
            )
        except Exception:  # noqa: BLE001
            # Upsert must not fail if search/profile config is incomplete.
            return

    def _update_existing_job(
        self,
        existing_id: int,
        *,
        job: RawJob,
        identity: JobIdentity,
        now: str,
        incoming_complete: bool,
        incoming_desc: str | None,
        stub_desc: str,
    ) -> int:
        """Apply update rules for an existing job row. Caller holds the write lock."""
        existing = self._conn.execute(
            "SELECT description, description_hash, description_complete, "
            "description_fetched_at, location_raw, enrichment_status, "
            "salary_min, salary_max, salary_currency, salary_raw FROM jobs WHERE id = ?",
            (existing_id,),
        ).fetchone()
        old_complete = bool(existing["description_complete"]) if existing else False
        old_desc = (existing["description"] if existing else None) or ""
        old_hash = existing["description_hash"] if existing else None
        old_fetched = existing["description_fetched_at"] if existing else None
        old_enrich = (existing["enrichment_status"] if existing else None) or "pending"

        if old_complete and not incoming_complete:
            # Preserve complete cached description; listing stub must not win.
            desc = old_desc
            desc_hash = old_hash
            complete_flag = 1
            fetched_at = old_fetched
        elif incoming_complete:
            desc = incoming_desc or stub_desc
            desc_hash = _hash_text(desc)
            complete_flag = 1
            fetched_at = job.description_fetched_at or now
        elif incoming_desc and (not old_desc or len(incoming_desc) > len(old_desc)):
            desc = incoming_desc
            desc_hash = _hash_text(desc)
            complete_flag = 0
            fetched_at = old_fetched
        else:
            desc = old_desc or stub_desc
            desc_hash = old_hash or _hash_text(desc)
            complete_flag = 1 if old_complete else 0
            fetched_at = old_fetched

        enrich_status = enrichment_status_for_job(
            ats_provider=identity.ats_provider or job.ats_provider,
            description_complete=bool(complete_flag),
            previous_status=old_enrich,
        )
        # Listing refresh of an already-complete Workday job keeps complete;
        # if TTL caller marks stale separately via mark_enrichment_stale.

        # ATS location is authoritative when present. Never keep a longer stale
        # string (e.g. twin-merge "Remote or Mississauga" over "Remote, USA").
        location = job.location_raw if (job.location_raw or "").strip() else None
        old_location = (existing["location_raw"] if existing else None) or ""
        location_changed = bool(
            location and old_location and str(location).strip() != str(old_location).strip()
        )

        salary_changed = False
        if existing is not None and (
            job.salary_min is not None
            or job.salary_max is not None
            or (job.salary_currency or "").strip()
            or (job.salary_raw or "").strip()
        ):
            salary_changed = (
                (job.salary_min is not None and job.salary_min != existing["salary_min"])
                or (job.salary_max is not None and job.salary_max != existing["salary_max"])
                or (
                    (job.salary_currency or "").strip()
                    and (job.salary_currency or "").strip().upper()
                    != ((existing["salary_currency"] or "").strip().upper())
                )
                or (
                    (job.salary_raw or "").strip()
                    and (job.salary_raw or "").strip()
                    != ((existing["salary_raw"] or "").strip())
                )
            )

        # Keep canonical_key / ats identity aligned with the current posting so
        # rediscovery does not re-collapse twins under a legacy company+title key.
        self._conn.execute(
            """
            UPDATE jobs SET
                last_seen = ?,
                removed_at = NULL,
                canonical_key = ?,
                location_raw = COALESCE(?, location_raw),
                apply_url = COALESCE(?, apply_url),
                url = COALESCE(?, url),
                description = ?,
                description_hash = ?,
                description_complete = ?,
                description_fetched_at = ?,
                enrichment_status = ?,
                salary_raw = COALESCE(?, salary_raw),
                salary_min = COALESCE(?, salary_min),
                salary_max = COALESCE(?, salary_max),
                salary_currency = COALESCE(?, salary_currency),
                posted_date = COALESCE(?, posted_date),
                source = COALESCE(?, source),
                ats_provider = COALESCE(?, ats_provider),
                ats_job_id = COALESCE(?, ats_job_id),
                department = COALESCE(?, department),
                status = CASE WHEN status = 'removed' THEN 'new' ELSE status END
            WHERE id = ?
            """,
            (
                now,
                identity.canonical_key,
                location,
                job.apply_url,
                identity.url or None,
                desc,
                desc_hash,
                complete_flag,
                fetched_at,
                enrich_status,
                job.salary_raw,
                job.salary_min,
                job.salary_max,
                job.salary_currency,
                job.posted_date,
                job.source,
                identity.ats_provider,
                identity.ats_job_id,
                _job_department(job),
                existing_id,
            ),
        )
        # Location/pay drive hard-filter eligibility; description_hash alone would
        # leave stale ELIGIBLE scores on the shortlist after a geo correction.
        if location_changed or salary_changed:
            self._conn.execute(
                "DELETE FROM job_scores WHERE job_id = ?", (existing_id,)
            )
        return existing_id

    def mark_missing_removed(
        self,
        *,
        source_prefix: str | None,
        seen_ids: set[int],
        companies: set[str] | None = None,
        now: str | None = None,
    ) -> int:
        """Mark jobs not seen in this run as removed. Returns count updated.

        Callers must only pass companies whose listing fetch completed fully.
        """
        stamp = now or _utcnow()
        if not seen_ids:
            return 0
        placeholders = ",".join("?" for _ in seen_ids)
        params: list[Any] = [stamp, *seen_ids]
        sql = f"""
            UPDATE jobs
            SET removed_at = ?, status = 'removed'
            WHERE removed_at IS NULL
              AND id NOT IN ({placeholders})
        """
        if source_prefix:
            sql += " AND source LIKE ?"
            params.append(f"{source_prefix}%")
        if companies:
            c_ph = ",".join("?" for _ in companies)
            sql += f" AND company IN ({c_ph})"
            params.extend(sorted(companies))
        with self.transaction():
            cur = self._conn.execute(sql, params)
            return cur.rowcount

    def workday_description_cache(
        self,
        *,
        company: str,
        ats_job_ids: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Return cached Workday descriptions keyed by ats_job_id and URL path id.

        Multi-key index lets hydration match list rows that only expose the path
        slug when bulletFields omit the requisition id.
        """
        return self.employer_description_cache(
            company=company,
            ats_providers=("workday",),
            ats_job_ids=ats_job_ids,
        )

    def employer_description_cache(
        self,
        *,
        company: str,
        ats_providers: tuple[str, ...] | list[str] | None = None,
        ats_job_ids: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Return cached complete descriptions keyed by ats_job_id and URL path id.

        When ``ats_providers`` is omitted, any provider for the employer is
        included so Paradox can reuse prior Workday Intact bodies on migration.
        """

        def _index_rows(rows: list[Any]) -> dict[str, dict[str, Any]]:
            out: dict[str, dict[str, Any]] = {}
            for row in rows:
                entry = dict(row)
                job_id = entry.get("ats_job_id")
                if job_id:
                    out[str(job_id)] = entry
                url = str(entry.get("url") or entry.get("apply_url") or "")
                if url:
                    path_id = url.rstrip("/").split("/")[-1].split("?")[0]
                    if path_id and path_id not in out:
                        out[path_id] = entry
            return out

        providers = [p.strip().lower() for p in (ats_providers or ()) if str(p).strip()]
        select_cols = (
            "ats_job_id, title, description, description_complete, "
            "description_fetched_at, location_raw, description_hash, url, apply_url"
        )
        if ats_job_ids:
            out: dict[str, dict[str, Any]] = {}
            for i in range(0, len(ats_job_ids), 400):
                chunk = ats_job_ids[i : i + 400]
                ph = ",".join("?" for _ in chunk)
                params: list[Any] = [company, *chunk]
                provider_sql = ""
                if providers:
                    p_ph = ",".join("?" for _ in providers)
                    provider_sql = f" AND LOWER(COALESCE(ats_provider, '')) IN ({p_ph})"
                    params.extend(providers)
                sql = f"""
                    SELECT {select_cols}
                    FROM jobs
                    WHERE company = ?
                      AND removed_at IS NULL AND ats_job_id IN ({ph})
                      {provider_sql}
                """
                rows = self._conn.execute(sql, params).fetchall()
                out.update(_index_rows(rows))
            return out

        clauses = [
            "company = ?",
            "removed_at IS NULL",
            "ats_job_id IS NOT NULL",
        ]
        params = [company]
        if providers:
            p_ph = ",".join("?" for _ in providers)
            clauses.append(f"LOWER(COALESCE(ats_provider, '')) IN ({p_ph})")
            params.extend(providers)
        sql = f"""
            SELECT {select_cols}
            FROM jobs
            WHERE {' AND '.join(clauses)}
        """
        rows = self._conn.execute(sql, params).fetchall()
        return _index_rows(rows)

    def get_job(self, job_id: int) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def count_enrichment_by_status(self) -> dict[str, int]:
        rows = self._conn.execute(
            """
            SELECT COALESCE(enrichment_status, 'pending') AS st, COUNT(*) AS n
            FROM jobs
            WHERE removed_at IS NULL
            GROUP BY COALESCE(enrichment_status, 'pending')
            """
        ).fetchall()
        return {str(r["st"]): int(r["n"]) for r in rows}

    def mark_enrichment_stale(self, *, ttl_s: float, ats_provider: str = "workday") -> int:
        """Mark complete descriptions older than TTL as stale (eligible for re-enrich)."""
        from datetime import timedelta

        cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=max(0.0, float(ttl_s)))
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.transaction():
            cur = self._conn.execute(
                """
                UPDATE jobs SET enrichment_status = 'stale'
                WHERE removed_at IS NULL
                  AND LOWER(COALESCE(ats_provider, '')) = LOWER(?)
                  AND description_complete = 1
                  AND enrichment_status = 'complete'
                  AND description_fetched_at IS NOT NULL
                  AND description_fetched_at < ?
                """,
                (ats_provider, cutoff),
            )
            return int(cur.rowcount or 0)

    def set_enrich_priorities(
        self,
        updates: list[tuple[int, int]],
        *,
        fingerprint: str | None = None,
    ) -> int:
        """Bulk-set ``(job_id, priority)``. Returns rows written."""
        if not updates:
            return 0
        with self.transaction():
            n = 0
            for jid, priority in updates:
                if fingerprint is not None:
                    self._conn.execute(
                        """
                        UPDATE jobs SET enrich_priority = ?, enrich_priority_fp = ?
                        WHERE id = ?
                        """,
                        (int(priority), fingerprint, int(jid)),
                    )
                else:
                    self._conn.execute(
                        "UPDATE jobs SET enrich_priority = ? WHERE id = ?",
                        (int(priority), int(jid)),
                    )
                n += 1
            return n

    def claim_enrichment_jobs(
        self,
        *,
        limit: int = 50,
        worker_id: str,
        lease_s: float = 120.0,
        ats_providers: list[str] | None = None,
        job_ids: list[int] | None = None,
        max_per_company: int | None = None,
        min_priority: int = 0,
        search_cfg: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Atomically claim pending/stale/failed jobs for enrichment (lease).

        Recovers expired ``processing`` leases. Optional ``job_ids`` claims a
        pre-selected fair batch (priority + employer diversity applied by caller).
        ``min_priority`` excludes clearly irrelevant rows so batches are not
        padded with off-track titles.

        When ``search_cfg`` is provided, Workday title+Canada incomplete rows are
        selected first (round-robin across Workday companies), then the remainder
        uses the existing fair_select path.
        """
        import uuid
        from datetime import timedelta

        from jobseek.enrich_priority import (
            fair_select_for_enrichment,
            select_enrichment_claim_batch,
        )

        now = datetime.now(timezone.utc)
        now_s = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        until = (now + timedelta(seconds=max(30.0, float(lease_s)))).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        providers = [p.lower() for p in (ats_providers or list(_ENRICH_REQUIRED_ATS))]
        ph = ",".join("?" for _ in providers)
        claimed: list[dict[str, Any]] = []
        min_pri = int(min_priority or 0)
        with self.transaction():
            # Release expired leases back to pending/stale.
            self._conn.execute(
                """
                UPDATE jobs SET
                    enrichment_status = CASE
                        WHEN description_complete = 1 THEN 'stale'
                        ELSE 'pending'
                    END,
                    enrich_lease_owner = NULL,
                    enrich_lease_until = NULL,
                    enrich_lease_token = NULL
                WHERE enrichment_status = 'processing'
                  AND enrich_lease_until IS NOT NULL
                  AND enrich_lease_until < ?
                """,
                (now_s,),
            )
            if job_ids is not None:
                id_list = [int(x) for x in job_ids][: max(int(limit), 0)]
            else:
                # Over-fetch then select. Include listing fields so the Workday
                # title+Canada first slice can run before general fair_select.
                # Workday first-slice candidates are fetched without min_priority
                # so newly listed Intact-class rows are not crowded out.
                pool_n = max(int(limit) * 8, int(limit) + 50)
                wd_pool_n = max(int(limit) * 4, int(limit) + 20)
                wd_rows = self._conn.execute(
                    """
                    SELECT id, company, title, location_raw, ats_provider,
                           description_complete, enrich_priority, first_seen
                    FROM jobs
                    WHERE removed_at IS NULL
                      AND LOWER(COALESCE(ats_provider, '')) = 'workday'
                      AND enrichment_status IN ('pending', 'stale', 'failed')
                      AND COALESCE(description_complete, 0) = 0
                      AND (
                        enrich_next_retry_at IS NULL
                        OR enrich_next_retry_at <= ?
                      )
                      AND (
                        enrich_lease_until IS NULL
                        OR enrich_lease_until < ?
                      )
                    ORDER BY enrich_priority DESC, first_seen DESC, id DESC
                    LIMIT ?
                    """,
                    (now_s, now_s, wd_pool_n),
                ).fetchall()
                rows = self._conn.execute(
                    f"""
                    SELECT id, company, title, location_raw, ats_provider,
                           description_complete, enrich_priority, first_seen
                    FROM jobs
                    WHERE removed_at IS NULL
                      AND LOWER(COALESCE(ats_provider, '')) IN ({ph})
                      AND enrichment_status IN ('pending', 'stale', 'failed')
                      AND COALESCE(enrich_priority, 0) >= ?
                      AND (
                        enrich_next_retry_at IS NULL
                        OR enrich_next_retry_at <= ?
                      )
                      AND (
                        enrich_lease_until IS NULL
                        OR enrich_lease_until < ?
                      )
                    ORDER BY enrich_priority DESC, first_seen DESC, id DESC
                    LIMIT ?
                    """,
                    (*providers, min_pri, now_s, now_s, pool_n),
                ).fetchall()
                by_id: dict[int, dict[str, Any]] = {}
                for r in list(wd_rows) + list(rows):
                    d = dict(r)
                    by_id[int(d["id"])] = d
                candidates = list(by_id.values())
                candidates.sort(
                    key=lambda r: (
                        -(int(r.get("enrich_priority") or 0)),
                        str(r.get("first_seen") or ""),
                        -int(r.get("id") or 0),
                    )
                )
                if search_cfg is not None:
                    selected = select_enrichment_claim_batch(
                        candidates,
                        limit=int(limit),
                        max_per_company=max_per_company,
                        min_priority=min_pri,
                        search_cfg=search_cfg,
                    )
                else:
                    selected = fair_select_for_enrichment(
                        candidates,
                        limit=int(limit),
                        max_per_company=max_per_company,
                        min_priority=min_pri,
                    )
                id_list = [int(r["id"]) for r in selected]

            for jid in id_list:
                token = uuid.uuid4().hex
                cur = self._conn.execute(
                    """
                    UPDATE jobs SET
                        enrichment_status = 'processing',
                        enrich_lease_owner = ?,
                        enrich_lease_until = ?,
                        enrich_lease_token = ?,
                        enrich_attempts = COALESCE(enrich_attempts, 0) + 1,
                        enrich_next_retry_at = NULL
                    WHERE id = ?
                      AND enrichment_status IN ('pending', 'stale', 'failed')
                      AND (
                        enrich_next_retry_at IS NULL
                        OR enrich_next_retry_at <= ?
                      )
                    """,
                    (worker_id, until, token, jid, now_s),
                )
                if cur.rowcount == 1:
                    full = self._conn.execute(
                        "SELECT * FROM jobs WHERE id = ?", (jid,)
                    ).fetchone()
                    if full:
                        claimed.append(dict(full))
        return claimed

    def renew_enrichment_lease(
        self,
        job_id: int,
        *,
        worker_id: str,
        lease_token: str,
        lease_s: float = 120.0,
    ) -> bool:
        """Extend lease if ownership matches. Returns False if lost."""
        from datetime import timedelta

        until = (
            datetime.now(timezone.utc) + timedelta(seconds=max(30.0, float(lease_s)))
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.transaction():
            cur = self._conn.execute(
                """
                UPDATE jobs SET enrich_lease_until = ?
                WHERE id = ?
                  AND enrichment_status = 'processing'
                  AND enrich_lease_owner = ?
                  AND enrich_lease_token = ?
                """,
                (until, int(job_id), worker_id, lease_token),
            )
            return cur.rowcount == 1

    def _lease_matches(
        self,
        job_id: int,
        *,
        worker_id: str | None,
        lease_token: str | None,
        require_active: bool = False,
    ) -> tuple[bool, Any]:
        """Return (ok, row). Caller must hold the write lock.

        When ``require_active`` is True the job must still be ``processing``
        under this worker/token (used for description writes).
        """
        row = self._conn.execute(
            """
            SELECT enrich_lease_owner, enrich_lease_token, enrichment_status,
                   description_complete, description, description_hash
            FROM jobs WHERE id = ?
            """,
            (int(job_id),),
        ).fetchone()
        if row is None:
            return False, None
        owner = row["enrich_lease_owner"]
        token = row["enrich_lease_token"]
        status = row["enrichment_status"]
        if require_active:
            if status != "processing":
                return False, row
            if worker_id is None or lease_token is None:
                return False, row
            if owner != worker_id or token != lease_token:
                return False, row
            return True, row
        if worker_id is not None and owner is not None and owner != worker_id:
            return False, row
        if lease_token is not None and token is not None and token != lease_token:
            return False, row
        return True, row

    def apply_leased_enrichment(
        self,
        job_id: int,
        *,
        worker_id: str,
        lease_token: str,
        enriched: RawJob,
    ) -> bool:
        """Atomically verify lease ownership, write enriched fields, mark complete.

        A stale worker whose lease was reclaimed cannot overwrite the current
        owner's description. Returns False when the lease does not match.
        """
        identity = JobIdentity.from_fields(
            company=enriched.company,
            title=enriched.title,
            url=enriched.url,
            ats_provider=enriched.ats_provider,
            ats_job_id=enriched.ats_job_id,
        )
        now = _utcnow()
        incoming_desc = (
            enriched.description if enriched.description not in (None, "") else None
        )
        incoming_complete = bool(enriched.description_complete and incoming_desc)
        with self.transaction():
            ok, row = self._lease_matches(
                job_id,
                worker_id=worker_id,
                lease_token=lease_token,
                require_active=True,
            )
            if not ok or row is None:
                return False
            self._update_existing_job(
                int(job_id),
                job=enriched,
                identity=identity,
                now=now,
                incoming_complete=incoming_complete,
                incoming_desc=incoming_desc,
                stub_desc=incoming_desc or enriched.title,
            )
            # _update_existing_job may already set enrichment_status=complete;
            # require matching lease ownership to clear the lease atomically.
            cur = self._conn.execute(
                """
                UPDATE jobs SET
                    enrichment_status = 'complete',
                    enrich_lease_owner = NULL,
                    enrich_lease_until = NULL,
                    enrich_lease_token = NULL,
                    enrich_last_error = NULL,
                    enrich_next_retry_at = NULL
                WHERE id = ?
                  AND enrich_lease_owner = ?
                  AND enrich_lease_token = ?
                """,
                (int(job_id), worker_id, lease_token),
            )
            if cur.rowcount != 1:
                # Lost the lease mid-write; roll back by raising so transaction undoes.
                raise RuntimeError(
                    f"apply_leased_enrichment: lease lost for job {job_id}"
                )
            return True

    def release_enrichment_claim(
        self,
        job_id: int,
        *,
        worker_id: str,
        lease_token: str | None = None,
        reason: str | None = None,
    ) -> bool:
        """Return a claimed job to ``pending`` for the next enrich batch.

        Used when a per-run time budget is hit so unfinished work carries over
        via the persisted DB instead of sitting in ``failed`` backoff.
        """
        with self.transaction():
            matched, row = self._lease_matches(
                job_id, worker_id=worker_id, lease_token=lease_token
            )
            if row is None or not matched:
                return False
            if row["enrichment_status"] != "processing":
                return False
            next_status = "stale" if int(row["description_complete"] or 0) else "pending"
            self._conn.execute(
                """
                UPDATE jobs SET
                    enrichment_status = ?,
                    enrich_lease_owner = NULL,
                    enrich_lease_until = NULL,
                    enrich_lease_token = NULL,
                    enrich_last_error = ?,
                    enrich_next_retry_at = NULL
                WHERE id = ?
                """,
                (
                    next_status,
                    (reason or "released for next enrich batch")[:500],
                    int(job_id),
                ),
            )
            return True

    def complete_enrichment(
        self,
        job_id: int,
        *,
        ok: bool,
        error: str | None = None,
        worker_id: str | None = None,
        lease_token: str | None = None,
        retry_backoff_s: float | None = None,
    ) -> bool:
        """Finish enrichment. Requires matching lease when worker_id/token given.

        Returns False when a stale worker lost the lease (no overwrite).
        Prefer ``apply_leased_enrichment`` when writing a new description so the
        lease check and body write share one transaction.
        """
        from datetime import timedelta

        with self.transaction():
            if worker_id is not None or lease_token is not None:
                matched, row = self._lease_matches(
                    job_id, worker_id=worker_id, lease_token=lease_token
                )
                if row is None:
                    return False
                if not matched:
                    return False
                owner = row["enrich_lease_owner"]
                status = row["enrichment_status"]
                # Idempotent success: already complete and lease cleared.
                if ok and status == "complete" and owner is None:
                    return True
                # Never demote a complete description via a failed completion.
                if not ok and status == "complete":
                    return False
                if not ok and status != "processing":
                    return False
                if ok and status not in ("processing", "complete"):
                    return False

            if ok:
                self._conn.execute(
                    """
                    UPDATE jobs SET
                        enrichment_status = 'complete',
                        enrich_lease_owner = NULL,
                        enrich_lease_until = NULL,
                        enrich_lease_token = NULL,
                        enrich_last_error = NULL,
                        enrich_next_retry_at = NULL
                    WHERE id = ?
                    """,
                    (int(job_id),),
                )
            else:
                attempts_row = self._conn.execute(
                    "SELECT enrich_attempts FROM jobs WHERE id = ?",
                    (int(job_id),),
                ).fetchone()
                attempts = int((attempts_row["enrich_attempts"] if attempts_row else 1) or 1)
                if retry_backoff_s is None:
                    # Exponential backoff: 2^min(attempts,6) minutes.
                    retry_backoff_s = float(min(2 ** min(attempts, 6), 64) * 60)
                # Allow retry_backoff_s=0 for immediate reclaim in tests / budget cuts.
                next_at = (
                    datetime.now(timezone.utc)
                    + timedelta(seconds=max(0.0, float(retry_backoff_s)))
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
                self._conn.execute(
                    """
                    UPDATE jobs SET
                        enrichment_status = 'failed',
                        enrich_lease_owner = NULL,
                        enrich_lease_until = NULL,
                        enrich_lease_token = NULL,
                        enrich_last_error = ?,
                        enrich_next_retry_at = ?
                    WHERE id = ?
                    """,
                    ((error or "enrichment failed")[:500], next_at, int(job_id)),
                )
            return True

    def list_jobs(
        self,
        *,
        min_score: float | None = None,
        status: str | None = None,
        limit: int = 50,
        score_kind: str = "deterministic",
        eligibility: str | None = "ELIGIBLE",
        require_complete: bool = True,
        enrichment_status: str | None = None,
        confirmed_only: bool | None = None,
    ) -> list[dict[str, Any]]:
        """List jobs with scores.

        ``eligibility`` defaults to ``ELIGIBLE``. When the caller asks for the
        default confirmed shortlist (ELIGIBLE), ``confirmed_only`` defaults to
        True so hard-filter FAIL rows (e.g. salary below floor) are excluded —
        geographic eligibility alone is never enough.

        Pass ``UNCERTAIN``, ``INELIGIBLE``, ``ALL``, or ``confirmed_only=False``
        to inspect other buckets.
        """
        from jobseek.shortlist import is_confirmed_match

        params: list[Any] = []
        clauses = ["j.removed_at IS NULL"]
        if require_complete and score_kind != "provisional":
            clauses.append("j.description_complete = 1")
        if enrichment_status:
            clauses.append("j.enrichment_status = ?")
            params.append(enrichment_status)
        if status:
            clauses.append("j.status = ?")
            params.append(status)
        join = ""
        select_score = (
            "NULL AS overall, NULL AS score_kind, NULL AS model, "
            "NULL AS hard_filter_json"
        )
        want_scores = min_score is not None or score_kind or eligibility
        if want_scores:
            join = """
                LEFT JOIN job_scores s
                  ON s.job_id = j.id
                 AND s.description_hash = j.description_hash
                 AND s.score_kind = ?
            """
            params.insert(0, score_kind or "deterministic")
            select_score = (
                "s.overall AS overall, s.score_kind AS score_kind, s.model AS model, "
                "s.hard_filter_json AS hard_filter_json"
            )
            if min_score is not None:
                clauses.append("s.overall >= ?")
                params.append(min_score)
        elig_filter = (eligibility or "").strip().upper()
        if confirmed_only is None:
            confirmed_only = elig_filter in ("", "ELIGIBLE", "CONFIRMED", "MATCH", "MATCHES")
        # Over-fetch when filtering eligibility / confirmed so LIMIT still fills.
        fetch_limit = limit
        if confirmed_only or (elig_filter and elig_filter not in ("ALL", "*")):
            fetch_limit = max(limit * 40, 200)
        params.append(fetch_limit)
        sql = f"""
            SELECT j.*, {select_score}
            FROM jobs j
            {join}
            WHERE {' AND '.join(clauses)}
            ORDER BY COALESCE(overall, 0) DESC, j.last_seen DESC
            LIMIT ?
        """
        rows = [dict(r) for r in self._conn.execute(sql, params).fetchall()]
        out: list[dict[str, Any]] = []
        for row in rows:
            if confirmed_only:
                if not is_confirmed_match(
                    row,
                    min_score=min_score,
                    require_complete=require_complete and score_kind != "provisional",
                ):
                    continue
            elif elig_filter and elig_filter not in ("ALL", "*"):
                if self._eligibility_from_score_row(row) != elig_filter:
                    continue
            out.append(row)
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _eligibility_from_score_row(row: dict[str, Any]) -> str:
        from jobseek.shortlist import parse_hard_filter

        return str(parse_hard_filter(row).get("eligibility") or "UNCERTAIN").upper()

    def count_scored_by_eligibility(
        self,
        *,
        score_kind: str = "deterministic",
        min_score: float | None = None,
    ) -> dict[str, int]:
        """Count scored jobs by hard-filter eligibility and confirmed-match gate."""
        from jobseek.shortlist import is_confirmed_match, parse_hard_filter

        params: list[Any] = [score_kind]
        score_clause = ""
        if min_score is not None:
            score_clause = "AND s.overall >= ?"
            params.append(min_score)
        rows = self._conn.execute(
            f"""
            SELECT j.description_complete, s.hard_filter_json, s.overall, s.score_kind
            FROM job_scores s
            JOIN jobs j ON j.id = s.job_id
            WHERE j.removed_at IS NULL
              AND s.score_kind = ?
              AND s.description_hash = j.description_hash
              {score_clause}
            """,
            params,
        ).fetchall()
        counts = {
            "ELIGIBLE": 0,
            "UNCERTAIN": 0,
            "INELIGIBLE": 0,
            "IRRELEVANT": 0,
            "relevant_uncertain": 0,
            "irrelevant": 0,
            "confirmed": 0,
            "geo_eligible_hard_fail": 0,
        }
        for row in rows:
            item = dict(row)
            parsed = parse_hard_filter(item)
            elig = str(parsed.get("eligibility") or "UNCERTAIN").upper()
            relevance = str(parsed.get("relevance") or "").upper() or None
            title_match = parsed.get("title_match")
            verdict = str(parsed.get("verdict") or "").upper()
            if elig not in ("ELIGIBLE", "UNCERTAIN", "INELIGIBLE", "IRRELEVANT"):
                elig = "UNCERTAIN"
            counts[elig] = counts.get(elig, 0) + 1
            is_irrelevant = (
                elig == "IRRELEVANT"
                or relevance == "NO_MATCH"
                or title_match is False
            )
            if is_irrelevant:
                counts["irrelevant"] += 1
            elif elig == "UNCERTAIN":
                counts["relevant_uncertain"] += 1
            if elig == "ELIGIBLE" and verdict == "FAIL":
                counts["geo_eligible_hard_fail"] += 1
            if is_confirmed_match(item, min_score=min_score, require_complete=True):
                counts["confirmed"] += 1
        return counts

    def _jobs_needing_score_sql(
        self,
        *,
        re_rank: bool,
        score_kind: str,
        current_model: str | None,
        config_fingerprint: str | None,
        count_only: bool = False,
        require_complete: bool | None = None,
    ) -> tuple[str, list[Any]]:
        """Build SQL for jobs that lack a valid score for the current config."""
        select = "COUNT(*)" if count_only else "j.*"
        # Confirmed ranking requires complete descriptions; provisional ranks the rest.
        if require_complete is None:
            require_complete = score_kind != "provisional"
        complete_clause = (
            "AND j.description_complete = 1"
            if require_complete
            else "AND (j.description_complete = 0 OR j.description_complete IS NULL)"
            if score_kind == "provisional"
            else ""
        )
        if re_rank:
            return (
                f"""
                SELECT {select} FROM jobs j
                WHERE j.removed_at IS NULL AND j.status != 'removed'
                {complete_clause}
                """,
                [],
            )
        if current_model and score_kind != "provisional":
            models = (
                list(current_model)
                if isinstance(current_model, (list, tuple, set))
                else [current_model]
            )
            placeholders = ",".join("?" for _ in models)
            sql = f"""
                SELECT {select} FROM jobs j
                WHERE j.removed_at IS NULL
                  AND j.status != 'removed'
                  AND j.description IS NOT NULL
                  {complete_clause}
                  AND NOT EXISTS (
                    SELECT 1 FROM job_scores s
                    WHERE s.job_id = j.id
                      AND s.description_hash = j.description_hash
                      AND s.model IN ({placeholders})
                      AND (
                        ? IS NULL
                        OR (s.config_fingerprint IS NOT NULL AND s.config_fingerprint = ?)
                      )
                  )
            """
            fp = config_fingerprint
            return sql, [*models, fp, fp]
        sql = f"""
            SELECT {select} FROM jobs j
            LEFT JOIN job_scores s
              ON s.job_id = j.id
             AND s.description_hash = j.description_hash
             AND s.score_kind = ?
             AND (? IS NULL OR s.config_fingerprint = ?)
            WHERE j.removed_at IS NULL
              AND j.status != 'removed'
              AND j.description IS NOT NULL
              {complete_clause}
              AND s.id IS NULL
        """
        fp = config_fingerprint
        return sql, [score_kind, fp, fp]

    def count_jobs_needing_score(
        self,
        *,
        re_rank: bool = False,
        score_kind: str = "deterministic",
        current_model: str | None = None,
        config_fingerprint: str | None = None,
        require_complete: bool | None = None,
    ) -> int:
        sql, params = self._jobs_needing_score_sql(
            re_rank=re_rank,
            score_kind=score_kind,
            current_model=current_model,
            config_fingerprint=config_fingerprint,
            count_only=True,
            require_complete=require_complete,
        )
        row = self._conn.execute(sql, params).fetchone()
        return int(row[0] if row else 0)

    def jobs_needing_score(
        self,
        *,
        limit: int = 50,
        re_rank: bool = False,
        score_kind: str = "deterministic",
        pool_size: int | None = None,
        current_model: str | None = None,
        title_priority: Any = None,
        config_fingerprint: str | None = None,
        require_complete: bool | None = None,
    ) -> list[dict[str, Any]]:
        from jobseek.rank.selection import select_jobs_fairly

        # Keep the candidate pool modest — large pools with title_priority make
        # incremental ranking feel hung on big databases.
        pool = pool_size or max(limit * 8, 400)
        base_sql, params = self._jobs_needing_score_sql(
            re_rank=re_rank,
            score_kind=score_kind,
            current_model=current_model,
            config_fingerprint=config_fingerprint,
            count_only=False,
            require_complete=require_complete,
        )
        order = (
            "ORDER BY j.last_seen DESC"
            if re_rank
            else "ORDER BY j.first_seen DESC"
        )
        sql = f"{base_sql} {order} LIMIT ?"
        rows = self._conn.execute(sql, (*params, pool)).fetchall()
        candidates = [dict(r) for r in rows]
        return select_jobs_fairly(
            candidates, limit=limit, title_priority=title_priority
        )

    def save_score(
        self,
        job_id: int,
        *,
        overall: float,
        scores: dict[str, float],
        hard_filter: dict[str, Any] | None,
        strengths: list[str],
        gaps: list[str],
        salary_alignment: str,
        rejection_reasons: list[str],
        evidence: list[str],
        model: str,
        description_hash: str,
        score_kind: str = "deterministic",
        config_fingerprint: str | None = None,
    ) -> None:
        with self.transaction():
            # Prefer upsert by (job_id, description_hash, score_kind); fall back
            # for older DBs that only unique on (job_id, description_hash).
            existing = self._conn.execute(
                """
                SELECT id FROM job_scores
                WHERE job_id = ? AND description_hash = ? AND score_kind = ?
                """,
                (job_id, description_hash, score_kind),
            ).fetchone()
            payload = (
                job_id,
                overall,
                json.dumps(scores),
                json.dumps(hard_filter) if hard_filter else None,
                json.dumps(strengths),
                json.dumps(gaps),
                salary_alignment,
                json.dumps(rejection_reasons),
                json.dumps(evidence),
                model,
                score_kind,
                description_hash,
                config_fingerprint,
                _utcnow(),
            )
            if existing:
                self._conn.execute(
                    """
                    UPDATE job_scores SET
                        overall = ?, scores_json = ?, hard_filter_json = ?,
                        strengths_json = ?, gaps_json = ?, salary_alignment = ?,
                        rejection_reasons_json = ?, evidence_json = ?, model = ?,
                        config_fingerprint = ?, scored_at = ?
                    WHERE id = ?
                    """,
                    (
                        overall,
                        json.dumps(scores),
                        json.dumps(hard_filter) if hard_filter else None,
                        json.dumps(strengths),
                        json.dumps(gaps),
                        salary_alignment,
                        json.dumps(rejection_reasons),
                        json.dumps(evidence),
                        model,
                        config_fingerprint,
                        _utcnow(),
                        int(existing["id"]),
                    ),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO job_scores (
                        job_id, overall, scores_json, hard_filter_json, strengths_json,
                        gaps_json, salary_alignment, rejection_reasons_json, evidence_json,
                        model, score_kind, description_hash, config_fingerprint, scored_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    payload,
                )
            # Hard-filter failures historically used score_kind=hard_filter while
            # confirmed shortlists read score_kind=deterministic — delete the
            # sibling hard_filter row when writing deterministic so stale PASS
            # rows cannot shadow a newer FAIL (and vice versa).
            if score_kind == "deterministic":
                self._conn.execute(
                    """
                    DELETE FROM job_scores
                    WHERE job_id = ? AND description_hash = ? AND score_kind = 'hard_filter'
                    """,
                    (job_id, description_hash),
                )
            elif score_kind == "hard_filter":
                self._conn.execute(
                    """
                    DELETE FROM job_scores
                    WHERE job_id = ? AND description_hash = ? AND score_kind = 'deterministic'
                    """,
                    (job_id, description_hash),
                )
            self._conn.execute(
                "UPDATE jobs SET status = 'ranked' WHERE id = ?", (job_id,)
            )

    def sync_application(self, company: str, role: str, status: str, notes: str = "") -> None:
        with self.transaction():
            self._conn.execute(
                """
                INSERT INTO applications (company, role, status, notes, company_norm, role_norm, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_norm, role_norm) DO UPDATE SET
                    status = excluded.status,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (
                    company,
                    role,
                    status,
                    notes,
                    normalize_text(company),
                    normalize_text(role),
                    _utcnow(),
                ),
            )

    def import_tracker_csv(self, path: Path) -> int:
        import csv

        if not path.is_file():
            return 0
        count = 0
        with path.open(encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                company = (row.get("company") or "").strip()
                role = (row.get("role") or "").strip()
                status = (row.get("status") or "").strip() or "applied"
                if not company or not role:
                    continue
                self.sync_application(company, role, status, row.get("notes") or "")
                count += 1
        return count

    def is_tracked(self, company: str, title: str) -> bool:
        row = self._conn.execute(
            """
            SELECT 1 FROM applications
            WHERE company_norm = ? AND role_norm = ?
            LIMIT 1
            """,
            (normalize_text(company), normalize_text(title)),
        ).fetchone()
        return row is not None

    def tracked_blocked_statuses(self) -> set[str]:
        return {
            "drafted",
            "applied",
            "interview",
            "offer",
            "hired",
            "rejected",
            "no_response",
            "offer_declined",
            "withdrawn",
        }

    def should_skip_recommendation(self, company: str, title: str) -> bool:
        row = self._conn.execute(
            """
            SELECT status FROM applications
            WHERE company_norm = ? AND role_norm = ?
            LIMIT 1
            """,
            (normalize_text(company), normalize_text(title)),
        ).fetchone()
        if not row:
            return False
        return (row["status"] or "").lower() in self.tracked_blocked_statuses()

    def start_run(self, kind: str) -> int:
        with self.transaction():
            cur = self._conn.execute(
                "INSERT INTO runs (kind, started_at, ok, summary_json) VALUES (?, ?, NULL, NULL)",
                (kind, _utcnow()),
            )
            return int(cur.lastrowid)

    def finish_run(self, run_id: int, *, ok: bool, summary: dict[str, Any]) -> None:
        with self.transaction():
            self._conn.execute(
                """
                UPDATE runs SET finished_at = ?, ok = ?, summary_json = ?
                WHERE id = ?
                """,
                (_utcnow(), 1 if ok else 0, json.dumps(summary, ensure_ascii=False), run_id),
            )

    def add_run_event(
        self, run_id: int, level: str, message: str, details: dict[str, Any] | None = None
    ) -> None:
        with self.transaction():
            self._conn.execute(
                """
                INSERT INTO run_events (run_id, level, message, details_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    level,
                    message,
                    json.dumps(details or {}, ensure_ascii=False),
                    _utcnow(),
                ),
            )

    def top_new_scored(
        self,
        *,
        limit: int = 10,
        min_score: float = 60.0,
        since: str | None = None,
        score_kind: str = "deterministic",
        eligibility: str | None = "ELIGIBLE",
        confirmed_only: bool | None = None,
    ) -> list[dict[str, Any]]:
        from jobseek.shortlist import is_confirmed_match

        # Over-fetch so filtering tracked applications + confirmed gate can still fill top_n
        fetch_limit = max(limit * 40, 200)
        params: list[Any] = [score_kind, min_score]
        since_clause = ""
        if since:
            since_clause = "AND j.first_seen >= ?"
            params.append(since)
        params.append(fetch_limit)
        rows = self._conn.execute(
            f"""
            SELECT j.*, s.overall, s.strengths_json, s.gaps_json, s.hard_filter_json,
                   s.salary_alignment, s.rejection_reasons_json, s.evidence_json,
                   s.scored_at, s.score_kind, s.model
            FROM jobs j
            JOIN job_scores s
              ON s.job_id = j.id
             AND s.description_hash = j.description_hash
             AND s.score_kind = ?
            WHERE j.removed_at IS NULL
              AND j.status = 'ranked'
              AND j.description_complete = 1
              AND s.score_kind != 'provisional'
              AND s.overall >= ?
              {since_clause}
            ORDER BY s.overall DESC, j.first_seen DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        elig_filter = (eligibility or "ELIGIBLE").strip().upper()
        if confirmed_only is None:
            confirmed_only = elig_filter in ("ELIGIBLE", "CONFIRMED", "MATCH", "MATCHES")
        results = []
        for row in rows:
            item = dict(row)
            if self.should_skip_recommendation(item["company"], item["title"]):
                continue
            if confirmed_only:
                if not is_confirmed_match(item, min_score=min_score, require_complete=True):
                    continue
            elif elig_filter not in ("ALL", "*"):
                if self._eligibility_from_score_row(item) != elig_filter:
                    continue
            results.append(item)
            if len(results) >= limit:
                break
        return results

    def save_digest(self, job_ids: list[int], *, emailed: bool = False) -> int:
        with self.transaction():
            cur = self._conn.execute(
                """
                INSERT INTO digests (created_at, job_ids_json, emailed)
                VALUES (?, ?, ?)
                """,
                (_utcnow(), json.dumps(job_ids), 1 if emailed else 0),
            )
            return int(cur.lastrowid)

    def last_digest_at(self) -> str | None:
        row = self._conn.execute(
            "SELECT created_at FROM digests ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row["created_at"] if row else None

    # --- Company registry -------------------------------------------------

    def upsert_company(
        self,
        *,
        name: str,
        careers_url: str | None = None,
        ats: str | None = None,
        board_token: str | None = None,
        validation_status: str = "unvalidated",
        last_success_at: str | None = None,
        last_error: str | None = None,
        industry: str | None = None,
        enabled: bool = True,
        notes: str | None = None,
        source: str = "yaml",
        domain: str | None = None,
        discovery_source: str | None = None,
        last_validated_at: str | None = None,
        last_job_fetch_at: str | None = None,
        failure_count: int | None = None,
        validation_evidence_json: str | None = None,
        excluded: bool | None = None,
        preserve_enabled: bool = False,
    ) -> int:
        name_norm = normalize_text(name)
        with self.transaction():
            existing = self._conn.execute(
                "SELECT * FROM companies WHERE name_norm = ?", (name_norm,)
            ).fetchone()
            if existing:
                next_enabled = int(existing["enabled"]) if preserve_enabled else (1 if enabled else 0)
                if excluded is not None:
                    next_excluded = 1 if excluded else 0
                else:
                    next_excluded = int(existing["excluded"] or 0) if "excluded" in existing.keys() else 0
                next_failures = (
                    int(failure_count)
                    if failure_count is not None
                    else int(existing["failure_count"] or 0)
                    if "failure_count" in existing.keys()
                    else 0
                )
                self._conn.execute(
                    """
                    UPDATE companies SET
                        careers_url = COALESCE(?, careers_url),
                        ats = COALESCE(?, ats),
                        board_token = COALESCE(?, board_token),
                        validation_status = ?,
                        last_success_at = COALESCE(?, last_success_at),
                        last_error = ?,
                        industry = COALESCE(?, industry),
                        enabled = ?,
                        notes = COALESCE(?, notes),
                        source = COALESCE(?, source),
                        domain = COALESCE(?, domain),
                        discovery_source = COALESCE(?, discovery_source),
                        last_validated_at = COALESCE(?, last_validated_at),
                        last_job_fetch_at = COALESCE(?, last_job_fetch_at),
                        failure_count = ?,
                        validation_evidence_json = COALESCE(?, validation_evidence_json),
                        excluded = ?
                    WHERE id = ?
                    """,
                    (
                        careers_url,
                        ats,
                        board_token,
                        validation_status,
                        last_success_at,
                        last_error,
                        industry,
                        next_enabled,
                        notes,
                        source,
                        domain,
                        discovery_source,
                        last_validated_at,
                        last_job_fetch_at,
                        next_failures,
                        validation_evidence_json,
                        next_excluded,
                        int(existing["id"]),
                    ),
                )
                return int(existing["id"])
            cur = self._conn.execute(
                """
                INSERT INTO companies (
                    name, name_norm, careers_url, ats, board_token, validation_status,
                    last_success_at, last_error, industry, enabled, notes, source,
                    domain, discovery_source, last_validated_at, last_job_fetch_at,
                    failure_count, validation_evidence_json, excluded
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    name_norm,
                    careers_url,
                    ats,
                    board_token,
                    validation_status,
                    last_success_at,
                    last_error,
                    industry,
                    1 if enabled else 0,
                    notes,
                    source,
                    domain,
                    discovery_source,
                    last_validated_at,
                    last_job_fetch_at,
                    int(failure_count or 0),
                    validation_evidence_json,
                    1 if excluded else 0,
                ),
            )
            return int(cur.lastrowid)

    def seed_companies_from_yaml(self, companies: list[dict[str, Any]]) -> int:
        count = 0
        for company in companies:
            name = company.get("name")
            if not name:
                continue
            name_norm = normalize_text(str(name))
            existing = self._conn.execute(
                """
                SELECT validation_status, failure_count, enabled, ats, excluded
                FROM companies WHERE name_norm = ?
                """,
                (name_norm,),
            ).fetchone()
            # Preserve prior validation from successful discovers
            status = "unvalidated"
            if existing and existing["validation_status"] in (
                "ok",
                "invalid",
                "empty",
                "unsupported",
                "transient",
                "excluded",
            ):
                status = str(existing["validation_status"])
            from jobseek.companies.domain_util import canonical_domain

            domain = company.get("domain") or canonical_domain(
                str(company.get("careers_url") or "")
            )
            yaml_enabled = bool(company.get("enabled", True))
            yaml_ats = str(company.get("ats") or "unknown").strip().lower() or "unknown"
            preserve_enabled = self._preserve_enabled_on_yaml_seed(
                existing=existing,
                yaml_enabled=yaml_enabled,
                yaml_ats=yaml_ats,
                validation_status=status,
            )
            self.upsert_company(
                name=str(name),
                careers_url=company.get("careers_url"),
                ats=yaml_ats,
                board_token=company.get("board_token") or company.get("site_slug"),
                validation_status=status,
                industry=company.get("industry"),
                enabled=yaml_enabled,
                notes=company.get("notes"),
                source=str(company.get("source") or "yaml"),
                domain=domain or None,
                discovery_source=company.get("discovery_source") or "builtin",
                preserve_enabled=preserve_enabled,
            )
            count += 1
        return count

    @staticmethod
    def _preserve_enabled_on_yaml_seed(
        *,
        existing: Any,
        yaml_enabled: bool,
        yaml_ats: str,
        validation_status: str,
    ) -> bool:
        """Decide whether a YAML seed should keep the DB ``enabled`` flag.

        Promote YAML ``enabled: true`` when the stored row is still disabled from
        the old unknown-ATS default, but keep explicit exclusions and deliberate
        disables (known ATS already stored as disabled) intact.
        """
        if existing is None:
            return False
        # Always preserve when YAML is not asking to enable (or row already on).
        if not yaml_enabled:
            return True
        if int(existing["enabled"] or 0) == 1:
            return True
        # Explicit exclusion must not be flipped on by a YAML enable.
        try:
            if int(existing["excluded"] or 0) == 1:
                return True
        except (KeyError, IndexError, TypeError):
            pass
        if (validation_status or "").strip().lower() == "excluded":
            return True
        db_ats = str(existing["ats"] or "unknown").strip().lower() or "unknown"
        yaml_ats_n = (yaml_ats or "unknown").strip().lower() or "unknown"
        # Stale unknown/empty ATS row + YAML now points at a real adapter → enable.
        if db_ats in ("", "unknown") and yaml_ats_n not in ("", "unknown"):
            return False
        return True

    def mark_company_fetch(
        self,
        name: str,
        *,
        ok: bool,
        ats: str | None = None,
        board_token: str | None = None,
        error: str | None = None,
        empty: bool = False,
    ) -> None:
        if ok:
            status = "empty" if empty else "ok"
            now = _utcnow()
            self.upsert_company(
                name=name,
                ats=ats,
                board_token=board_token,
                validation_status=status,
                last_success_at=now,
                last_job_fetch_at=now,
                last_error=None,
                failure_count=0,
                source="discover",
                preserve_enabled=True,
            )
            return
        existing = self._conn.execute(
            "SELECT failure_count FROM companies WHERE name_norm = ?",
            (normalize_text(name),),
        ).fetchone()
        failures = int(existing["failure_count"] or 0) + 1 if existing else 1
        self.upsert_company(
            name=name,
            ats=ats,
            board_token=board_token,
            validation_status="invalid",
            last_error=error or "fetch failed",
            failure_count=failures,
            source="discover",
            preserve_enabled=True,
        )

    def list_companies(
        self,
        *,
        ats: str | None = None,
        status: str | None = None,
        enabled: bool | None = None,
        excluded: bool | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if ats:
            clauses.append("ats = ?")
            params.append(ats)
        if status:
            clauses.append("validation_status = ?")
            params.append(status)
        if enabled is not None:
            clauses.append("enabled = ?")
            params.append(1 if enabled else 0)
        if excluded is not None:
            clauses.append("excluded = ?")
            params.append(1 if excluded else 0)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM companies {where} ORDER BY name COLLATE NOCASE",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def company_stats(self) -> dict[str, Any]:
        by_ats = {
            row["ats"] or "unknown": row["n"]
            for row in self._conn.execute(
                "SELECT ats, COUNT(*) AS n FROM companies GROUP BY ats"
            ).fetchall()
        }
        by_status = {
            row["validation_status"] or "unvalidated": row["n"]
            for row in self._conn.execute(
                "SELECT validation_status, COUNT(*) AS n FROM companies GROUP BY validation_status"
            ).fetchall()
        }
        enabled = self._conn.execute(
            "SELECT COUNT(*) AS n FROM companies WHERE enabled = 1 AND IFNULL(excluded, 0) = 0"
        ).fetchone()["n"]
        failures = [
            dict(r)
            for r in self._conn.execute(
                """
                SELECT name, ats, failure_count, last_error, validation_status
                FROM companies
                WHERE IFNULL(failure_count, 0) > 0
                ORDER BY failure_count DESC, name COLLATE NOCASE
                LIMIT 20
                """
            ).fetchall()
        ]
        return {
            "total": sum(by_status.values()),
            "enabled": enabled,
            "by_ats": by_ats,
            "by_status": by_status,
            "top_failures": failures,
        }

    def import_seen_jobs_json(self, path: Path) -> int:
        if not path.is_file():
            return 0
        doc = json.loads(path.read_text(encoding="utf-8"))
        seen = doc.get("seen", doc) if isinstance(doc, dict) else {}
        if not isinstance(seen, dict):
            return 0
        count = 0
        for _key, entry in seen.items():
            if not isinstance(entry, dict):
                continue
            company = entry.get("company") or ""
            title = entry.get("title") or ""
            url = entry.get("url") or ""
            if not company or not title or not url:
                continue
            description = entry.get("description") or title
            job = RawJob(
                company=company,
                title=title,
                url=url,
                source=f"import:{entry.get('portal') or entry.get('source') or 'seen_jobs'}",
                location_raw=entry.get("location"),
                posted_date=entry.get("posted_date"),
                description=description,
            )
            job_id, _ = self.upsert_job(job, seen_at=entry.get("first_seen") or _utcnow())
            # Carry over prior rank fields when present
            rank_score = entry.get("rank_score")
            if rank_score is not None:
                try:
                    overall = float(rank_score)
                except (TypeError, ValueError):
                    overall = None
                if overall is not None:
                    gaps = entry.get("gaps") or []
                    if isinstance(gaps, str):
                        gaps = [gaps]
                    self.save_score(
                        job_id,
                        overall=overall,
                        scores={"imported": overall},
                        hard_filter={
                            "verdict": entry.get("location_verdict") or "FLAG",
                            "reasons": ["imported from seen_jobs.json"],
                        },
                        strengths=[],
                        gaps=list(gaps)[:10],
                        salary_alignment="",
                        rejection_reasons=[],
                        evidence=[],
                        model="imported",
                        description_hash=_hash_text(description),
                        score_kind="deterministic",
                    )
                    status = entry.get("status")
                    if status:
                        with self.transaction():
                            self._conn.execute(
                                "UPDATE jobs SET status = ? WHERE id = ?",
                                (str(status), job_id),
                            )
            count += 1
        return count
