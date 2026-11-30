"""Actions jobseek state cache: version gate, integrity, prepare/validate."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from jobseek.db.store import Database
from jobseek.models import RawJob
from jobseek.state_cache import (
    JOBSEEK_STATE_CACHE_VERSION,
    discard_db,
    prepare_state_for_cache,
    read_version_file,
    validate_restored_state,
    version_path_for,
    write_version_file,
)
from scripts.validate_jobseek_state import main as validate_main


def _seed_db(path: Path) -> Database:
    db = Database(path)
    job = RawJob(
        company="Intact",
        title="Senior AI Developer",
        url="https://example.com/job/1",
        apply_url="https://example.com/job/1",
        source="workday",
        ats_provider="workday",
        ats_job_id="R1",
        location_raw="Toronto, ON",
        description="Build AI systems in Canada.",
        description_complete=True,
    )
    db.upsert_job(job)
    db.close()
    return db


class StateCacheValidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "jobseek.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_missing_db_is_fresh_ok(self) -> None:
        summary = validate_restored_state(self.db_path)
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["action"], "fresh")
        self.assertFalse(self.db_path.exists())

    def test_version_mismatch_discards(self) -> None:
        _seed_db(self.db_path)
        write_version_file(version_path_for(self.db_path), JOBSEEK_STATE_CACHE_VERSION + 99)
        summary = validate_restored_state(self.db_path)
        self.assertEqual(summary["action"], "invalidated_version")
        self.assertFalse(self.db_path.exists())
        self.assertTrue(summary["discarded"])

    def test_matching_version_restores(self) -> None:
        _seed_db(self.db_path)
        write_version_file(version_path_for(self.db_path), JOBSEEK_STATE_CACHE_VERSION)
        summary = validate_restored_state(self.db_path)
        self.assertEqual(summary["action"], "restored")
        self.assertTrue(self.db_path.exists())
        # first_seen preserved across reopen
        db = Database(self.db_path)
        rows = db._conn.execute("SELECT first_seen, last_seen, title FROM jobs").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["first_seen"])
        self.assertEqual(rows[0]["title"], "Senior AI Developer")
        db.close()

    def test_corrupt_db_discards(self) -> None:
        self.db_path.write_bytes(b"not a sqlite database")
        write_version_file(version_path_for(self.db_path), JOBSEEK_STATE_CACHE_VERSION)
        summary = validate_restored_state(self.db_path)
        self.assertIn(summary["action"], {"invalidated_integrity", "invalidated_schema"})
        self.assertFalse(self.db_path.exists())

    def test_prepare_writes_version_and_checkpoints(self) -> None:
        _seed_db(self.db_path)
        # Create a WAL by writing while journal_mode=WAL (Database sets WAL).
        db = Database(self.db_path)
        db._conn.execute(
            "UPDATE jobs SET description = description || ' x' WHERE id = 1"
        )
        db._conn.commit()
        db.close()
        summary = prepare_state_for_cache(self.db_path)
        self.assertTrue(summary["ok"], summary)
        self.assertEqual(
            read_version_file(version_path_for(self.db_path)),
            JOBSEEK_STATE_CACHE_VERSION,
        )


class StateCacheCliTests(unittest.TestCase):
    def test_cli_validate_and_prepare(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobseek.db"
            _seed_db(path)
            self.assertEqual(validate_main(["prepare", "--db", str(path)]), 0)
            self.assertEqual(validate_main(["validate", "--db", str(path)]), 0)
            # Corrupt + wrong version → validate still exits 0 after discard
            path.write_bytes(b"trash")
            write_version_file(version_path_for(path), 1)
            self.assertEqual(validate_main(["validate", "--db", str(path)]), 0)
            self.assertFalse(path.exists())


class DiscardHelpersTests(unittest.TestCase):
    def test_discard_removes_sidecars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "jobseek.db"
            db.write_text("x", encoding="utf-8")
            wal = Path(f"{db}-wal")
            wal.write_text("y", encoding="utf-8")
            write_version_file(version_path_for(db), 1)
            removed = discard_db(db)
            self.assertFalse(db.exists())
            self.assertFalse(wal.exists())
            self.assertGreaterEqual(len(removed), 2)


if __name__ == "__main__":
    unittest.main()
