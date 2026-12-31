"""Department extraction supports bare-Engineer software gating after upsert."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jobseek.db.store import Database
from jobseek.filters.tracks import department_from_job, title_matches_selected_tracks
from jobseek.models import RawJob


class DepartmentPersistenceTests(unittest.TestCase):
    def test_department_from_ashby_payload(self):
        job = {
            "title": "Engineer",
            "raw_payload": {"department": "Engineering", "title": "Engineer"},
        }
        self.assertEqual(department_from_job(job), "Engineering")
        self.assertTrue(
            title_matches_selected_tracks(
                "Engineer",
                {"tracks": ["software_engineering"]},
                job=job,
            )
        )

    def test_upsert_persists_department_from_raw_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.sqlite")
            job = RawJob(
                company="Xero",
                title="Senior Engineer",
                url="https://jobs.ashbyhq.com/xero/abc",
                source="ashby",
                ats_provider="ashby",
                ats_job_id="abc",
                raw_payload={"department": "Engineering", "title": "Senior Engineer"},
                description="Build software.",
                description_complete=True,
            )
            job_id, is_new = db.upsert_job(job)
            self.assertTrue(is_new)
            row = db.get_job(job_id)
            self.assertIsNotNone(row)
            assert row is not None
            self.assertEqual(row.get("department"), "Engineering")
            self.assertTrue(
                title_matches_selected_tracks(
                    row["title"],
                    {"tracks": ["software_engineering"]},
                    job=row,
                )
            )
            db.close()


if __name__ == "__main__":
    unittest.main()
