"""SmartRecruiters adapter: pagination + detail (mocked HTTP)."""

from __future__ import annotations

import json
import unittest

from jobseek.adapters.smartrecruiters import SmartRecruitersAdapter
from jobseek.http_client import HttpResponse


class _FakeClient:
    def __init__(self, pages: list, details: dict[str, object] | None = None):
        self.pages = list(pages)
        self.details = details or {}
        self.get_calls: list[str] = []

    def get(self, url, *, params=None, headers=None):
        self.get_calls.append(url)
        if "/postings/" in url and not url.rstrip("/").endswith("postings"):
            # detail
            pid = url.rstrip("/").split("/")[-1]
            body = self.details.get(pid)
            if body is None:
                return HttpResponse(404, "{}", url)
            return HttpResponse(200, json.dumps(body), url)
        if not self.pages:
            return HttpResponse(200, json.dumps({"content": [], "totalFound": 0}), url)
        payload = self.pages.pop(0)
        return HttpResponse(200, json.dumps(payload), url)


class SmartRecruitersPaginationTests(unittest.TestCase):
    def test_paginates_and_builds_jobs(self):
        page1 = {
            "totalFound": 2,
            "content": [
                {
                    "id": "p1",
                    "name": "Software Engineer",
                    "url": "https://jobs.smartrecruiters.com/acme/p1",
                    "jobAd": {
                        "sections": {
                            "jobDescription": {"text": "<p>Build systems in Canada.</p>"}
                        }
                    },
                    "locations": [{"city": "Toronto", "region": "ON", "country": "Canada"}],
                }
            ],
        }
        page2 = {
            "totalFound": 2,
            "content": [
                {
                    "id": "p2",
                    "name": "Data Engineer",
                    "url": "https://jobs.smartrecruiters.com/acme/p2",
                    "jobAd": {"jobDescription": "Pipelines"},
                    "locations": [{"city": "Vancouver", "country": "Canada"}],
                }
            ],
        }
        client = _FakeClient([page1, page2])
        adapter = SmartRecruitersAdapter(client=client)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {"name": "Acme", "ats": "smartrecruiters", "board_token": "acme"}
        )
        self.assertEqual(result.raw_status, 200)
        self.assertTrue(result.listing_complete)
        self.assertEqual(len(result.jobs), 2)
        self.assertEqual({j.ats_job_id for j in result.jobs}, {"p1", "p2"})
        self.assertTrue(result.jobs[0].description_complete)
        self.assertIn("Toronto", result.jobs[0].location_raw or "")

    def test_list_location_object_populates_location_raw(self):
        """Public list API uses singular ``location`` (not locations[]); capture at list time."""
        from jobseek.adapters.smartrecruiters import _location

        # Recorded Assent/Ubisoft-style list row (2026-11-30).
        item = {
            "id": "744000164375759",
            "name": "Senior Level Artist",
            "url": "https://jobs.smartrecruiters.com/ubisoft2/744000164375759",
            "location": {
                "city": "Toronto",
                "region": "ON",
                "country": "ca",
                "remote": False,
                "hybrid": False,
                "fullLocation": "Toronto, ON, Canada",
            },
        }
        self.assertEqual(_location(item), "Toronto, ON, Canada")

        page = {"totalFound": 1, "content": [item]}
        client = _FakeClient([page])
        adapter = SmartRecruitersAdapter(client=client)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {"name": "Ubisoft", "ats": "smartrecruiters", "board_token": "ubisoft2"}
        )
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(result.jobs[0].location_raw, "Toronto, ON, Canada")

    def test_list_location_country_code_and_remote_flag(self):
        from jobseek.adapters.smartrecruiters import _location

        item = {
            "location": {
                "city": "Montreal",
                "region": "QC",
                "country": "ca",
                "remote": True,
                "hybrid": False,
            }
        }
        loc = _location(item)
        self.assertIsNotNone(loc)
        assert loc is not None
        self.assertIn("Montreal", loc)
        self.assertIn("Canada", loc)
        self.assertIn("Remote", loc)

    def test_location_absent_stays_none(self):
        from jobseek.adapters.smartrecruiters import _location

        self.assertIsNone(_location({"id": "x", "name": "Engineer"}))

    def test_detail_fetch(self):
        client = _FakeClient(
            [],
            details={
                "p1": {
                    "id": "p1",
                    "name": "Software Engineer",
                    "jobAd": {
                        "sections": {
                            "jobDescription": {"text": "<p>Full description</p>"}
                        }
                    },
                    "locations": [{"city": "Toronto", "country": "Canada"}],
                }
            },
        )
        adapter = SmartRecruitersAdapter(client=client)  # type: ignore[arg-type]
        detail, err = adapter.fetch_detail("acme", "p1")
        self.assertIsNone(err)
        assert detail is not None
        self.assertEqual(detail["name"], "Software Engineer")


class DiscoverRegistersSmartRecruiters(unittest.TestCase):
    def test_adapter_registered(self):
        from jobseek.discover import ADAPTERS

        self.assertIn("smartrecruiters", ADAPTERS)


if __name__ == "__main__":
    unittest.main()
