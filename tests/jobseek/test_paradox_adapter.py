"""Paradox career-site adapter: pagination, JSON-LD details, Intact fixtures."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jobseek.adapters.detector import detect_from_html
from jobseek.adapters.paradox import (
    ParadoxAdapter,
    build_list_url,
    extract_jobposting_ld,
    extract_preload_state,
    is_paradox_html,
    normalize_paradox_job,
    parse_paradox_base,
)
from jobseek.db.store import Database
from jobseek.http_client import HttpResponse
from jobseek.identity import JobIdentity
from jobseek.models import RawJob

FIXTURES = Path(__file__).parent / "fixtures"


def _html(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class _FakeClient:
    def __init__(self, routes: dict[str, str], *, status: int = 200):
        self.routes = routes
        self.status = status
        self.get_calls: list[str] = []

    def get(self, url, *, params=None, headers=None):
        self.get_calls.append(url)
        for key, body in self.routes.items():
            if key in url:
                return HttpResponse(self.status, body, url)
        return HttpResponse(404, "missing", url)


class ParadoxParseTests(unittest.TestCase):
    def test_is_paradox_html_and_preload(self):
        html = _html("paradox_list_complete.html")
        self.assertTrue(is_paradox_html(html))
        state = extract_preload_state(html)
        self.assertIsNotNone(state)
        assert state is not None
        self.assertEqual(state["jobSearch"]["totalJob"], 2)
        self.assertEqual(len(state["jobSearch"]["jobs"]), 2)

    def test_json_ld_detail(self):
        html = _html("paradox_detail_r157335.html")
        ld = extract_jobposting_ld(html)
        self.assertIsNotNone(ld)
        assert ld is not None
        self.assertEqual(ld["title"], "Senior SQL developer")
        self.assertEqual(ld["identifier"]["value"], "R157335")
        self.assertIn("101,800", ld["description"])

    def test_parse_base_and_list_url(self):
        base = parse_paradox_base(
            {
                "careers_url": "https://careers.intactfc.com/",
                "board_token": "careers.intactfc.com",
            }
        )
        self.assertEqual(base, "https://careers.intactfc.com")
        url = build_list_url(
            base or "",
            page_number=1,
            page_size=20,
            filters={"country": ["Canada"], "category": ["Technology"]},
        )
        self.assertIn("page_number=1", url)
        self.assertIn("filter%5Bcountry%5D%5B0%5D=Canada", url)
        self.assertIn("filter%5Bcategory%5D%5B0%5D=Technology", url)

    def test_detector_prefers_paradox(self):
        html = _html("paradox_list_complete.html")
        # Include a Workday apply link so detector must prefer Paradox markers.
        html = html.replace(
            "</body>",
            '<a href="https://intactfc.wd3.myworkdayjobs.com/intactfc/job/x_R1">apply</a></body>',
        )
        det = detect_from_html(html, "https://careers.intactfc.com/jobs")
        self.assertIsNotNone(det)
        assert det is not None
        self.assertEqual(det.ats, "paradox")
        self.assertEqual(det.board_token, "careers.intactfc.com")


class ParadoxAdapterTests(unittest.TestCase):
    def test_paginates_and_hydrates_details(self):
        list_html = _html("paradox_list_complete.html")
        detail_html = _html("paradox_detail_r157335.html")
        # Second job detail: reuse same LD with different title/id via simple replace
        detail2 = detail_html.replace("R157335", "R157334").replace(
            "Senior SQL developer", "Specialist SQL Developer"
        )
        client = _FakeClient(
            {
                "/jobs?": list_html,
                "/senior-sql-developer/job/R157335": detail_html,
                "/specialist-sql-developer/job/R157334": detail2,
            }
        )
        adapter = ParadoxAdapter(client=client, fetch_details=True)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Intact",
                "ats": "paradox",
                "board_token": "careers.intactfc.com",
                "careers_url": "https://careers.intactfc.com/",
                "paradox_filters": {"country": ["Canada"]},
            }
        )
        self.assertEqual(result.raw_status, 200)
        self.assertTrue(result.listing_complete)
        self.assertEqual(len(result.jobs), 2)
        self.assertEqual({j.ats_job_id for j in result.jobs}, {"R157335", "R157334"})
        self.assertTrue(all(j.ats_provider == "paradox" for j in result.jobs))
        self.assertTrue(all(j.description_complete for j in result.jobs))
        senior = next(j for j in result.jobs if j.ats_job_id == "R157335")
        self.assertIn("careers.intactfc.com", senior.url)
        self.assertTrue((senior.apply_url or "").startswith("http"))
        self.assertIn("Montr", senior.location_raw or "")
        self.assertEqual(senior.salary_min, 101800.0)
        self.assertEqual(senior.salary_max, 124400.0)
        self.assertEqual(senior.salary_currency, "CAD")
        self.assertGreater(result.details_fetched, 0)

    def test_list_only_skips_details(self):
        list_html = _html("paradox_list_complete.html")
        client = _FakeClient({"/jobs?": list_html})
        adapter = ParadoxAdapter(client=client, fetch_details=False)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Intact",
                "careers_url": "https://careers.intactfc.com/",
                "board_token": "careers.intactfc.com",
            }
        )
        self.assertEqual(len(result.jobs), 2)
        self.assertTrue(all(not j.description_complete for j in result.jobs))
        self.assertEqual(result.details_fetched, 0)
        self.assertTrue(all(c.endswith("/jobs") or "/jobs?" in c for c in client.get_calls))

    def test_incomplete_listing_when_http_error(self):
        client = _FakeClient({"/jobs?": "nope"}, status=503)
        adapter = ParadoxAdapter(client=client)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {"name": "Intact", "careers_url": "https://careers.intactfc.com/"}
        )
        self.assertFalse(result.listing_complete)
        self.assertEqual(result.jobs, [])
        self.assertTrue(result.errors)

    def test_description_cache_avoids_detail_http(self):
        list_html = _html("paradox_list_complete.html")
        client = _FakeClient({"/jobs?": list_html})
        cache = {
            "R157335": {
                "ats_job_id": "R157335",
                "description": "Cached body with CAD 101,800 - 124,400 range.",
                "description_complete": True,
                "description_fetched_at": "2026-12-20T00:00:00Z",
                "location_raw": "Montréal, QC, Canada",
            },
            "R157334": {
                "ats_job_id": "R157334",
                "description": "Other cached JD hybrid work model.",
                "description_complete": True,
                "description_fetched_at": "2026-12-20T00:00:00Z",
            },
        }
        adapter = ParadoxAdapter(
            client=client,  # type: ignore[arg-type]
            fetch_details=True,
            description_ttl_s=7 * 24 * 3600,
        )
        result = adapter.fetch_company(
            {
                "name": "Intact",
                "careers_url": "https://careers.intactfc.com/",
                "board_token": "careers.intactfc.com",
            },
            description_cache=cache,
        )
        self.assertEqual(len(result.jobs), 2)
        self.assertEqual(result.details_cached, 2)
        self.assertEqual(result.details_fetched, 0)
        self.assertTrue(all("/job/" not in u for u in client.get_calls))


class ParadoxDedupMigrationTests(unittest.TestCase):
    def test_paradox_reuses_workday_row_by_requisition(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            workday = RawJob(
                company="Intact",
                title="Senior SQL developer",
                url="https://intactfc.wd3.myworkdayjobs.com/intactfc/job/Montral-Quebec-CAN/Senior-SQL-developer_R157335/apply",
                apply_url="https://intactfc.wd3.myworkdayjobs.com/intactfc/job/Montral-Quebec-CAN/Senior-SQL-developer_R157335/apply",
                source="workday",
                ats_provider="workday",
                ats_job_id="R157335",
                location_raw="Montréal, Quebec, CAN",
                description="Prior Workday body",
                description_complete=True,
            )
            wid, is_new = db.upsert_job(workday)
            self.assertTrue(is_new)

            paradox = RawJob(
                company="Intact",
                title="Senior SQL developer",
                url="https://careers.intactfc.com/senior-sql-developer/job/R157335",
                apply_url="https://intactfc.wd3.myworkdayjobs.com/intactfc/job/Montral-Quebec-CAN/Senior-SQL-developer_R157335/apply",
                source="paradox",
                ats_provider="paradox",
                ats_job_id="R157335",
                location_raw="Montréal, QC, Canada",
                description="Fresh Paradox JSON-LD body with hybrid work model",
                description_complete=True,
            )
            pid, is_new2 = db.upsert_job(paradox)
            self.assertFalse(is_new2)
            self.assertEqual(wid, pid)

            row = db.get_job(wid)
            assert row is not None
            self.assertEqual(row["ats_provider"], "paradox")
            self.assertEqual(row["source"], "paradox")
            self.assertEqual(row["ats_job_id"], "R157335")
            self.assertIn("careers.intactfc.com", row["url"])
            self.assertIn("Fresh Paradox", row["description"])

            # Incomplete listing must not wipe complete description.
            stub = RawJob(
                company="Intact",
                title="Senior SQL developer",
                url="https://careers.intactfc.com/senior-sql-developer/job/R157335",
                source="paradox",
                ats_provider="paradox",
                ats_job_id="R157335",
                description=None,
                description_complete=False,
            )
            db.upsert_job(stub)
            row2 = db.get_job(wid)
            assert row2 is not None
            self.assertTrue(row2["description_complete"])
            self.assertIn("Fresh Paradox", row2["description"])
            db.close()

    def test_identity_url_pattern_for_paradox(self):
        ident = JobIdentity.from_fields(
            company="Intact",
            title="Senior SQL developer",
            url="https://careers.intactfc.com/senior-sql-developer/job/R157335",
            ats_provider="paradox",
            ats_job_id="R157335",
        )
        self.assertIn("paradox", ident.canonical_key)
        self.assertIn("r157335", ident.canonical_key.casefold())


class ParadoxNormalizeTests(unittest.TestCase):
    def test_normalize_uses_config_company_name(self):
        listing = {
            "title": "Senior SQL developer",
            "requisitionID": "R157335",
            "reference": "R157335",
            "brandName": "Intact Financial Corporation",
            "originalURL": "senior-sql-developer/job/R157335",
            "applyURL": "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/x_R157335/apply",
            "isRemote": False,
            "locations": [
                {
                    "city": "Montréal",
                    "stateAbbr": "QC",
                    "country": "Canada",
                    "isRemote": False,
                }
            ],
        }
        ld = extract_jobposting_ld(_html("paradox_detail_r157335.html"))
        job = normalize_paradox_job(
            company_name="Intact",
            base="https://careers.intactfc.com",
            listing=listing,
            detail_ld=ld,
        )
        self.assertIsNotNone(job)
        assert job is not None
        self.assertEqual(job.company, "Intact")
        self.assertTrue(job.description_complete)
        self.assertIn("Hybrid", job.location_raw or "")
        # Paradox applyURL ends with /apply on the Workday host — strip so
        # public_id matches historical Workday exports.
        self.assertEqual(
            job.apply_url,
            "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/x_R157335",
        )
        self.assertFalse((job.apply_url or "").rstrip("/").casefold().endswith("/apply"))


if __name__ == "__main__":
    unittest.main()
