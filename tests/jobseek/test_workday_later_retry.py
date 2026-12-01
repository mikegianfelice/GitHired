"""Workday discover later-retry after page-0 429 (mocked HTTP / fake sleep)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from jobseek.adapters.base import AdapterResult
from jobseek.db.store import Database
from jobseek.discover import run_discover
from jobseek.models import RawJob


def _wd_company(name: str = "Intact") -> dict:
    return {
        "name": name,
        "ats": "workday",
        "enabled": True,
        "board_token": "intactfc.wd3.myworkdayjobs.com/intactfc/intactfc",
        "careers_url": "https://intactfc.wd3.myworkdayjobs.com/intactfc",
    }


def _search_workday_only() -> dict:
    return {
        "sources": {
            "greenhouse": False,
            "lever": False,
            "ashby": False,
            "career_pages": False,
            "linkedin_search_index": False,
            "workday": True,
            "workday_company_concurrency": 1,
            "company_concurrency": 1,
            "workday_list_budget_s": 90,
        }
    }


class _ScriptedWorkday:
    """Template/clone stand-in that returns scripted AdapterResults per call."""

    def __init__(self, results: list[AdapterResult]):
        self._results = list(results)
        self.fetch_calls = 0
        self.companies: list[str] = []

    def clone(self, **_kwargs):
        return self

    def fetch_company(self, company, description_cache=None):
        self.fetch_calls += 1
        self.companies.append(str(company.get("name") or ""))
        if not self._results:
            return AdapterResult(
                raw_status=429,
                errors=["workday list at offset 0: HTTP 429"],
                listing_complete=False,
                hydration_complete=False,
                timing={"list_rate_limited": 1.0, "list_s": 1.0},
            )
        return self._results.pop(0)


def _rate_limited_result() -> AdapterResult:
    return AdapterResult(
        request_key="workday:intactfc.wd3.myworkdayjobs.com/intactfc/intactfc",
        raw_status=429,
        errors=["workday list at offset 0: HTTP 429"],
        listing_complete=False,
        hydration_complete=False,
        timing={"list_rate_limited": 1.0, "list_s": 12.0, "list_pages_ok": 0.0},
    )


def _ok_result(company: str = "Intact") -> AdapterResult:
    job = RawJob(
        company=company,
        title="Software Developer",
        url="https://intactfc.wd3.myworkdayjobs.com/en-US/intactfc/job/X_R1",
        source="workday",
        ats_provider="workday",
        ats_job_id="R1",
        location_raw="Toronto, ON",
        description="",
    )
    return AdapterResult(
        request_key="workday:intactfc.wd3.myworkdayjobs.com/intactfc/intactfc",
        raw_status=200,
        jobs=[job],
        listing_complete=True,
        hydration_complete=True,
        timing={"list_s": 5.0, "list_pages_ok": 1.0},
    )


class WorkdayLaterRetryTests(unittest.TestCase):
    def test_rate_limited_company_retried_once_and_can_succeed(self):
        scripted = _ScriptedWorkday([_rate_limited_result(), _ok_result()])
        companies = [_wd_company()]
        search = _search_workday_only()
        sleeps: list[float] = []

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            with (
                patch("jobseek.discover.load_companies", return_value=companies),
                patch("jobseek.discover.load_search", return_value=search),
                patch(
                    "jobseek.companies.registry.load_community_companies",
                    return_value=[],
                ),
                patch.dict("jobseek.discover.ADAPTERS", {"workday": lambda *a, **k: scripted}),
                patch("jobseek.discover.time.sleep", side_effect=sleeps.append),
                patch(
                    "jobseek.http_client.workday_http_client",
                    return_value=MagicMock(),
                ),
            ):
                # workday_description_cache is a Database method — leave real.
                summary = run_discover(db, detect_unknown=False)

            self.assertEqual(scripted.fetch_calls, 2)
            self.assertEqual(scripted.companies, ["Intact", "Intact"])
            self.assertTrue(sleeps)
            self.assertGreaterEqual(sleeps[0], 30.0)
            self.assertLessEqual(sleeps[0], 60.0)
            self.assertIn("Intact", summary.get("boards_ok") or [])
            self.assertEqual(summary.get("workday_later_retry"), ["Intact"])
            failures = [
                f
                for f in summary.get("board_failures") or []
                if f.get("company") == "Intact"
            ]
            self.assertEqual(failures, [])
            # Jobs persisted from successful later retry.
            self.assertGreaterEqual(summary.get("fetched", 0), 1)
            # Successful listing_complete → eligible for removal tracking.
            self.assertNotIn("Intact", summary.get("incomplete_boards") or [])
            db.close()

    def test_second_failure_stays_failed_does_not_mark_removed(self):
        scripted = _ScriptedWorkday([_rate_limited_result(), _rate_limited_result()])
        companies = [_wd_company()]
        search = _search_workday_only()

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            existing = RawJob(
                company="Intact",
                title="Existing Engineer",
                url="https://intactfc.wd3.myworkdayjobs.com/en-US/intactfc/job/Old_R9",
                source="workday",
                ats_provider="workday",
                ats_job_id="R9",
                description="Remote Canada",
            )
            job_id, _ = db.upsert_job(existing)

            with (
                patch("jobseek.discover.load_companies", return_value=companies),
                patch("jobseek.discover.load_search", return_value=search),
                patch(
                    "jobseek.companies.registry.load_community_companies",
                    return_value=[],
                ),
                patch.dict("jobseek.discover.ADAPTERS", {"workday": lambda *a, **k: scripted}),
                patch("jobseek.discover.time.sleep", side_effect=lambda _s: None),
                patch(
                    "jobseek.http_client.workday_http_client",
                    return_value=MagicMock(),
                ),
            ):
                summary = run_discover(db, detect_unknown=False)

            self.assertEqual(scripted.fetch_calls, 2)
            self.assertNotIn("Intact", summary.get("boards_ok") or [])
            failures = [
                f
                for f in summary.get("board_failures") or []
                if f.get("company") == "Intact"
            ]
            self.assertEqual(len(failures), 1)
            self.assertTrue(failures[0].get("later_retry"))
            row = db.get_job(job_id)
            self.assertIsNone(row["removed_at"])
            self.assertNotEqual(row["status"], "removed")
            self.assertEqual(summary.get("removed_marked", 0), 0)
            db.close()


if __name__ == "__main__":
    unittest.main()
