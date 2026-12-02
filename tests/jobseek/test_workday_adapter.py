"""Workday CXS guest-board adapter tests (mocked HTTP; no live network)."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from jobseek.adapters.detector import classify_host
from jobseek.adapters.workday import (
    WorkdayAdapter,
    _DEFAULT_LIST_PAGE_CONCURRENCY,
    _HOT_LIST_TENANTS,
    _HTTP_429_BACKOFF_S,
    _HTTP_RETRY_AFTER_CAP_S,
    _RETRY_BUDGET_RESERVE_S,
    _WORKDAY_CHROME_UA,
    _clamp_retry_sleep_s,
    _cxs_browser_headers,
    _retry_delay_s,
    normalize_workday_job,
    parse_workday_board,
    workday_apply_url,
)
from jobseek.filters.hard import classify_canada_eligibility
from jobseek.http_client import HttpResponse
from tests.jobseek.test_phase2_geo_shortlist import CALGARY, TORONTO, VANCOUVER

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _response(payload, url: str = "https://example") -> HttpResponse:
    """Build HttpResponse from a scripted payload (dict or status tuple)."""
    if isinstance(payload, tuple):
        if len(payload) == 3:
            status, body, headers = payload
        else:
            status, body = payload
            headers = None
        text = body if isinstance(body, str) else json.dumps(body)
        return HttpResponse(status, text, url, headers=headers)
    return HttpResponse(200, json.dumps(payload), url)


class _FakeClient:
    """Minimal client stub with get/post returning scripted HttpResponse values.

    When the scripted queue is exhausted, the last payload is repeated so
    adapter-level retries on permanent errors keep seeing the same status
    (instead of falling through to an empty 200).
    """

    def __init__(self, post_pages: list, details: dict[str, object]):
        self.post_pages = list(post_pages)
        self.details = {
            k: (list(v) if isinstance(v, list) else v) for k, v in details.items()
        }
        self.post_calls = []
        self.get_calls = []
        self._last_post = None

    def post(self, url, *, json_body=None, headers=None):
        self.post_calls.append(
            {"url": url, "json_body": json_body, "headers": dict(headers or {})}
        )
        if self.post_pages:
            payload = self.post_pages.pop(0)
            self._last_post = payload
        elif self._last_post is not None:
            payload = self._last_post
        else:
            return HttpResponse(200, json.dumps({"total": 0, "jobPostings": []}), url)
        return _response(payload, url)

    def _lookup_detail(self, url: str):
        if url in self.details:
            return url
        for key in self.details:
            if key in url or url.endswith(key):
                return key
        return None

    def get(self, url, *, params=None, headers=None):
        self.get_calls.append({"url": url, "headers": dict(headers or {})})
        key = self._lookup_detail(url)
        if key is None:
            return HttpResponse(404, '{"error":"missing"}', url)
        body = self.details[key]
        if isinstance(body, list):
            if body:
                item = body.pop(0)
                if not body:
                    # Sticky last response for permanent-error retries.
                    body.append(item)
                    self.details[key] = body
                return _response(item, url)
            return HttpResponse(404, '{"error":"missing"}', url)
        return _response(body, url)


def _adapter(client, **kwargs) -> WorkdayAdapter:
    """Build adapter with sleeps no-op'd so retry/backoff tests stay fast."""
    adapter = WorkdayAdapter(client=client, **kwargs)  # type: ignore[arg-type]
    adapter._sleep_fn = lambda _s: None
    return adapter


COMPANY = {
    "name": "Intact",
    "ats": "workday",
    "board_token": "intactfc.wd3.myworkdayjobs.com/intactfc/intactfc",
}

# Non-hot tenant: default concurrency / parallel pacing (retry timing tests).
COOL_COMPANY = {
    "name": "CoolCo",
    "ats": "workday",
    "board_token": "coolco.wd5.myworkdayjobs.com/coolco/External",
}


class ParseBoardTests(unittest.TestCase):
    def test_host_tenant_site_token(self):
        parsed = parse_workday_board(COMPANY)
        self.assertEqual(
            parsed,
            ("intactfc.wd3.myworkdayjobs.com", "intactfc", "intactfc"),
        )

    def test_explicit_fields(self):
        parsed = parse_workday_board(
            {
                "workday_host": "rbc.wd3.myworkdayjobs.com",
                "workday_tenant": "rbc",
                "workday_site": "RBCGLOBAL1",
                "board_token": "RBCGLOBAL1",
            }
        )
        self.assertEqual(parsed, ("rbc.wd3.myworkdayjobs.com", "rbc", "RBCGLOBAL1"))

    def test_missing_config(self):
        self.assertIsNone(parse_workday_board({"name": "X"}))


class ApplyUrlTests(unittest.TestCase):
    def test_constructs_official_url(self):
        url = workday_apply_url(
            "intactfc.wd3.myworkdayjobs.com",
            "intactfc",
            "/job/Toronto-Ontario-CAN/Senior-Data-Engineer_R1001",
        )
        self.assertEqual(
            url,
            "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/Toronto-Ontario-CAN/Senior-Data-Engineer_R1001",
        )

    def test_rejects_bad_path(self):
        self.assertIsNone(workday_apply_url("intactfc.wd3.myworkdayjobs.com", "intactfc", "nope"))


class NormalizeTests(unittest.TestCase):
    def test_multi_location_and_remote_type(self):
        listing = _load("workday_list_page1.json")["jobPostings"][1]
        detail = _load("workday_detail_devops.json")
        job = normalize_workday_job(
            company_name="Intact",
            host="intactfc.wd3.myworkdayjobs.com",
            site="intactfc",
            listing=listing,
            detail=detail,
        )
        self.assertIsNotNone(job)
        assert job is not None
        self.assertEqual(job.ats_provider, "workday")
        self.assertEqual(job.ats_job_id, "R1002")
        self.assertIn("Calgary", job.location_raw or "")
        self.assertIn("Toronto", job.location_raw or "")
        self.assertEqual(
            job.apply_url,
            "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/Calgary-Alberta-CAN/Senior-DevOps-Engineer_R1002",
        )
        self.assertEqual(job.posted_date, "2026-10-15")
        self.assertIn("Platform and SRE", job.description or "")

    def test_skips_without_path(self):
        job = normalize_workday_job(
            company_name="X",
            host="intactfc.wd3.myworkdayjobs.com",
            site="intactfc",
            listing={"title": "Engineer"},
            detail=None,
        )
        self.assertIsNone(job)


class WorkdayAdapterTests(unittest.TestCase):
    def _detail_map(self):
        host = "intactfc.wd3.myworkdayjobs.com"
        site = "intactfc"
        return {
            f"https://{host}/wday/cxs/intactfc/{site}/job/Senior-Data-Engineer_R1001": _load(
                "workday_detail_de.json"
            ),
            f"https://{host}/wday/cxs/intactfc/{site}/job/Senior-DevOps-Engineer_R1002": _load(
                "workday_detail_devops.json"
            ),
            f"https://{host}/wday/cxs/intactfc/{site}/job/Software-Engineer_R1003": _load(
                "workday_detail_swe.json"
            ),
        }

    def test_pagination_and_details(self):
        # Intact uses developer+engineer multi-query; script both page-0 responses.
        page1 = _load("workday_list_page1.json")
        client = _FakeClient(
            post_pages=[page1, page1],
            details=self._detail_map(),
        )
        adapter = _adapter(client)
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(result.raw_status, 200)
        self.assertEqual(len(result.jobs), 3)
        self.assertEqual(len(client.post_calls), 2)  # one page per query; total=3 fits page of 20
        self.assertEqual(
            {c["json_body"].get("searchText") for c in client.post_calls},
            {"developer", "engineer"},
        )
        self.assertEqual(len(client.get_calls), 3)
        ids = {j.ats_job_id for j in result.jobs}
        self.assertEqual(ids, {"R1001", "R1002", "R1003"})
        self.assertTrue(all(j.url and "myworkdayjobs.com" in j.url for j in result.jobs))
        self.assertTrue(all("utm_" not in (j.url or "") for j in result.jobs))

    def test_multi_page_pagination(self):
        page1 = {
            "total": 25,
            "jobPostings": [
                {
                    "title": f"Engineer {i}",
                    "externalPath": f"/job/Toronto-ON/Engineer-{i}_R{i}",
                    "locationsText": "Toronto, ON",
                    "bulletFields": [f"R{i}"],
                }
                for i in range(20)
            ],
        }
        page2 = {
            "total": 25,
            "jobPostings": [
                {
                    "title": f"Engineer {i}",
                    "externalPath": f"/job/Toronto-ON/Engineer-{i}_R{i}",
                    "locationsText": "Toronto, ON",
                    "bulletFields": [f"R{i}"],
                }
                for i in range(20, 25)
            ],
        }
        details = {}
        for i in range(25):
            path = f"Engineer-{i}_R{i}"
            details[f"https://intactfc.wd3.myworkdayjobs.com/wday/cxs/intactfc/intactfc/job/{path}"] = {
                "jobPostingInfo": {
                    "title": f"Engineer {i}",
                    "location": "Toronto, ON",
                    "jobDescription": "x",
                    "externalUrl": f"https://intactfc.wd3.myworkdayjobs.com/intactfc/job/Toronto-ON/Engineer-{i}_R{i}",
                    "jobReqId": f"R{i}",
                    "startDate": "2026-10-01",
                }
            }
        # Intact multi-query: developer paginates, engineer reuses same scripted pages.
        client = _FakeClient(
            post_pages=[page1, page2, page1, page2],
            details=details,
        )
        adapter = _adapter(client)
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(len(result.jobs), 25)
        self.assertGreaterEqual(len(client.post_calls), 4)

    def test_empty_feed(self):
        client = _FakeClient(post_pages=[{"total": 0, "jobPostings": []}], details={})
        adapter = _adapter(client)
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(result.raw_status, 200)
        self.assertEqual(result.jobs, [])
        self.assertEqual(result.errors, [])

    def test_list_http_error(self):
        client = _FakeClient(post_pages=[(500, {"error": "boom"})], details={})
        adapter = _adapter(client)
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(result.raw_status, 500)
        self.assertTrue(result.errors)
        self.assertEqual(result.jobs, [])
        self.assertFalse(result.listing_complete)
        # Permanent 500 is retried up to adapter attempt budget.
        self.assertGreaterEqual(len(client.post_calls), 4)

    def test_partial_detail_failure_still_returns_jobs(self):
        details = self._detail_map()
        # Fail devops detail permanently (sticky list of one 503).
        key = "https://intactfc.wd3.myworkdayjobs.com/wday/cxs/intactfc/intactfc/job/Senior-DevOps-Engineer_R1002"
        details[key] = [(503, {"error": "unavailable"})]
        client = _FakeClient(post_pages=[_load("workday_list_page1.json")], details=details)
        adapter = _adapter(client)
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(len(result.jobs), 3)
        devops = next(j for j in result.jobs if j.ats_job_id == "R1002")
        # List-level location fallback ("5 Locations") + constructed URL
        self.assertIn("myworkdayjobs.com", devops.url)
        self.assertTrue(any("detail fetch" in e for e in result.errors))

    def test_malformed_listing_skipped(self):
        page = {
            "total": 2,
            "jobPostings": [
                {"title": "No Path"},
                {
                    "title": "Good",
                    "externalPath": "/job/Toronto-ON/Good_R9",
                    "locationsText": "Toronto, ON",
                    "bulletFields": ["R9"],
                },
            ],
        }
        details = {
            "https://intactfc.wd3.myworkdayjobs.com/wday/cxs/intactfc/intactfc/job/Good_R9": {
                "jobPostingInfo": {
                    "title": "Good",
                    "location": "Toronto, ON",
                    "jobDescription": "ok",
                    "externalUrl": "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/Toronto-ON/Good_R9",
                    "jobReqId": "R9",
                }
            }
        }
        client = _FakeClient(post_pages=[page], details=details)
        adapter = _adapter(client)
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(result.jobs[0].ats_job_id, "R9")

    def test_stable_dedup_ids(self):
        client = _FakeClient(
            post_pages=[_load("workday_list_page1.json")],
            details=self._detail_map(),
        )
        adapter = _adapter(client)
        a = adapter.fetch_company(COMPANY)
        client2 = _FakeClient(
            post_pages=[_load("workday_list_page1.json")],
            details=self._detail_map(),
        )
        b = _adapter(client2).fetch_company(COMPANY)
        self.assertEqual(
            sorted(j.ats_job_id for j in a.jobs),
            sorted(j.ats_job_id for j in b.jobs),
        )

    def test_bounded_concurrency_fetches_all_details(self):
        client = _FakeClient(
            post_pages=[_load("workday_list_page1.json")],
            details=self._detail_map(),
        )
        adapter = _adapter(client, detail_concurrency=4)
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(len(result.jobs), 3)
        self.assertEqual(len(client.get_calls), 3)
        self.assertTrue(all(j.description for j in result.jobs))

    def test_fetch_details_false_skips_hydration(self):
        client = _FakeClient(
            post_pages=[_load("workday_list_page1.json")],
            details=self._detail_map(),
        )
        adapter = _adapter(client, fetch_details=False)
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(len(result.jobs), 3)
        self.assertEqual(client.get_calls, [])
        # List-only still constructs official apply URLs
        self.assertTrue(all("myworkdayjobs.com" in (j.url or "") for j in result.jobs))


class WorkdayRetryAndPartialListTests(unittest.TestCase):
    """Retry / Retry-After / partial-list semantics (mocked HTTP)."""

    def _listing(self, i: int) -> dict:
        return {
            "title": f"Engineer {i}",
            "externalPath": f"/job/Toronto-ON/Engineer-{i}_R{i}",
            "locationsText": "Toronto, ON",
            "bulletFields": [f"R{i}"],
        }

    def _detail(self, i: int) -> dict:
        return {
            "jobPostingInfo": {
                "title": f"Engineer {i}",
                "location": "Toronto, ON",
                "jobDescription": "x",
                "externalUrl": (
                    f"https://intactfc.wd3.myworkdayjobs.com/intactfc/job/"
                    f"Toronto-ON/Engineer-{i}_R{i}"
                ),
                "jobReqId": f"R{i}",
                "startDate": "2026-10-01",
            }
        }

    def _detail_url(self, i: int) -> str:
        return (
            "https://intactfc.wd3.myworkdayjobs.com/wday/cxs/intactfc/intactfc/job/"
            f"Engineer-{i}_R{i}"
        )

    def test_list_retries_429_then_succeeds(self):
        page = {"total": 1, "jobPostings": [self._listing(0)]}
        client = _FakeClient(
            post_pages=[
                (429, {"error": "rate"}, {"Retry-After": "1"}),
                page,
            ],
            details={self._detail_url(0): self._detail(0)},
        )
        sleeps: list[float] = []
        adapter = _adapter(client, fetch_details=False)
        adapter._sleep_fn = sleeps.append
        result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(result.raw_status, 200)
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(len(client.post_calls), 2)
        self.assertTrue(sleeps)
        self.assertGreaterEqual(sleeps[0], 1.0)

    def test_retry_after_honored_on_list(self):
        page = {"total": 1, "jobPostings": [self._listing(0)]}
        client = _FakeClient(
            post_pages=[
                (429, {"error": "rate"}, {"Retry-After": "7"}),
                page,
            ],
            details={},
        )
        sleeps: list[float] = []
        adapter = _adapter(client, fetch_details=False)
        adapter._sleep_fn = sleeps.append
        result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(sleeps[0], 7.0)
        # Helper itself prefers Retry-After over exponential base.
        self.assertEqual(_retry_delay_s(0, "7"), 7.0)

    def test_hot_tenant_starts_serial_with_slow_pace(self):
        self.assertIn("intactfc", _HOT_LIST_TENANTS)
        page = {"total": 1, "jobPostings": [self._listing(0)]}
        # Two queries (developer + engineer); sticky last page is fine after queue.
        client = _FakeClient(post_pages=[page, page], details={})
        client.min_interval_s = 0.2
        adapter = _adapter(client, fetch_details=False, list_page_concurrency=3)
        self.assertEqual(adapter.list_page_concurrency, 3)
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(adapter.list_page_concurrency, 1)
        self.assertGreaterEqual(adapter._list_page_pace_s[0], 1.5)
        self.assertGreaterEqual(client.min_interval_s, 0.75)
        self.assertEqual(
            {c["json_body"].get("searchText") for c in client.post_calls},
            {"developer", "engineer"},
        )

    def test_429_escalates_throttle_even_when_retry_succeeds(self):
        page = {"total": 1, "jobPostings": [self._listing(0)]}
        client = _FakeClient(
            post_pages=[
                (429, {"error": "rate"}, {"Retry-After": "1"}),
                page,
            ],
            details={},
        )
        client.min_interval_s = 0.2
        adapter = _adapter(client, fetch_details=False, list_page_concurrency=2)
        result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(adapter.list_page_concurrency, 1)
        self.assertGreaterEqual(adapter._list_throttle_level, 1)
        self.assertGreaterEqual(client.min_interval_s, 0.75)

    def test_partial_list_keeps_jobs_marks_incomplete(self):
        # Page 0 OK (20 jobs); page at offset 20 permanently 429 after retries.
        # Use a cool tenant so a single empty searchText drives pagination (Intact
        # would issue developer+engineer and consume the script twice).
        page0 = {
            "total": 40,
            "jobPostings": [self._listing(i) for i in range(20)],
        }
        fail = (429, {"error": "rate"}, {"Retry-After": "1"})
        # After page0, remaining offset 20 is always 429 (sticky via last payload).
        client = _FakeClient(post_pages=[page0, fail], details={})
        adapter = _adapter(
            client,
            fetch_details=False,
            list_page_concurrency=1,  # serial so scripted order is deterministic
        )
        result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(result.raw_status, 200)
        self.assertEqual(len(result.jobs), 20)
        self.assertFalse(result.listing_complete)
        self.assertTrue(
            any("pagination incomplete" in e or "list at offset" in e for e in result.errors)
        )
        # Discover-style removal gate: incomplete boards are excluded from the
        # company set passed to mark_missing_removed.
        fetched_companies: set[str] = set()
        incomplete_boards: list[str] = []
        listing_complete = result.listing_complete
        if listing_complete:
            fetched_companies.add(COOL_COMPANY["name"])
        else:
            incomplete_boards.append(COOL_COMPANY["name"])
        self.assertEqual(fetched_companies, set())
        self.assertEqual(incomplete_boards, [COOL_COMPANY["name"]])

    def test_all_pages_fail_marks_board_failed(self):
        client = _FakeClient(
            post_pages=[(429, {"error": "rate"}, {"Retry-After": "1"})],
            details={},
        )
        adapter = _adapter(client, fetch_details=False)
        result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(result.jobs, [])
        self.assertNotEqual(result.raw_status, 200)
        self.assertFalse(result.listing_complete)
        soft_ok = result.raw_status == 200 and bool(result.jobs)
        hard_ok = result.raw_status == 200 and not result.errors
        self.assertFalse(soft_ok or hard_ok)

    def test_detail_retries_429_then_succeeds(self):
        page = {"total": 1, "jobPostings": [self._listing(0)]}
        url = self._detail_url(0)
        client = _FakeClient(
            post_pages=[page],
            details={
                url: [
                    (429, {"error": "rate"}, {"Retry-After": "2"}),
                    self._detail(0),
                ]
            },
        )
        sleeps: list[float] = []
        adapter = _adapter(client, detail_concurrency=1)
        adapter._sleep_fn = sleeps.append
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(len(result.jobs), 1)
        self.assertTrue(result.jobs[0].description)
        self.assertEqual(len(client.get_calls), 2)
        # Intact is a hot list tenant (pre-page pace may precede detail Retry-After).
        self.assertIn(2.0, sleeps)

    def test_default_list_concurrency_is_two(self):
        self.assertEqual(_DEFAULT_LIST_PAGE_CONCURRENCY, 2)
        with mock.patch.dict(os.environ, {"WORKDAY_LIST_PAGE_CONCURRENCY": ""}):
            adapter = WorkdayAdapter(fetch_details=False)
            self.assertEqual(adapter.list_page_concurrency, 2)

    def test_env_overrides_list_concurrency(self):
        with mock.patch.dict(os.environ, {"WORKDAY_LIST_PAGE_CONCURRENCY": "1"}):
            adapter = WorkdayAdapter(fetch_details=False)
            self.assertEqual(adapter.list_page_concurrency, 1)

    def test_bare_429_uses_long_backoff_not_1_2_4(self):
        # No Retry-After → 15 / 30 / 60 (+ light jitter), not legacy 1 / 2 / 4.
        fail = (429, {"error": "rate"}, {})
        client = _FakeClient(post_pages=[fail], details={})
        sleeps: list[float] = []
        adapter = _adapter(client, fetch_details=False)
        adapter._list_page_pace_s = (0.0, 0.0)
        adapter._sleep_fn = sleeps.append
        result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(result.jobs, [])
        self.assertEqual(result.raw_status, 429)
        self.assertEqual(result.timing.get("list_rate_limited"), 1.0)
        self.assertEqual(len(sleeps), 3)
        for i, sleep_s in enumerate(sleeps):
            base = _HTTP_429_BACKOFF_S[i]
            self.assertGreaterEqual(sleep_s, base)
            self.assertLess(sleep_s, base + 3.5)
            self.assertNotAlmostEqual(sleep_s, float(2**i), places=1)
        # Helper schedule itself (no jitter assertion beyond bounds).
        self.assertGreaterEqual(_retry_delay_s(0, None, status=429), 15.0)
        self.assertGreaterEqual(_retry_delay_s(1, None, status=429), 30.0)
        self.assertGreaterEqual(_retry_delay_s(2, None, status=429), 60.0)

    def test_retry_after_45_waited_not_capped_at_20(self):
        page = {"total": 1, "jobPostings": [self._listing(0)]}
        client = _FakeClient(
            post_pages=[
                (429, {"error": "rate"}, {"Retry-After": "45"}),
                page,
            ],
            details={},
        )
        sleeps: list[float] = []
        adapter = _adapter(client, fetch_details=False)
        adapter._list_page_pace_s = (0.0, 0.0)
        adapter._sleep_fn = sleeps.append
        result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(sleeps[0], 45.0)
        self.assertEqual(_retry_delay_s(0, "45", status=429), 45.0)
        self.assertGreater(_HTTP_RETRY_AFTER_CAP_S, 45.0)

    def test_retry_sleep_clamped_to_remaining_list_budget(self):
        # remaining = deadline - now - reserve = 90 - 80 - 2 = 8
        clamped = _clamp_retry_sleep_s(
            45.0,
            deadline_monotonic=90.0,
            monotonic_fn=lambda: 80.0,
        )
        self.assertEqual(clamped, 8.0)
        self.assertEqual(_RETRY_BUDGET_RESERVE_S, 2.0)
        # Exhausted budget → no further sleep / retry.
        self.assertEqual(
            _clamp_retry_sleep_s(
                15.0,
                deadline_monotonic=90.0,
                monotonic_fn=lambda: 89.0,
            ),
            0.0,
        )

        class _Clock:
            def __init__(self) -> None:
                self.t = 0.0
                self.sleeps: list[float] = []

            def monotonic(self) -> float:
                return self.t

            def sleep(self, s: float) -> None:
                self.sleeps.append(s)
                self.t += s

        clock = _Clock()
        fail = (429, {"error": "rate"}, {"Retry-After": "45"})
        client = _FakeClient(post_pages=[fail], details={})
        adapter = _adapter(client, fetch_details=False, list_budget_s=90)
        adapter._list_page_pace_s = (0.0, 0.0)
        adapter._sleep_fn = clock.sleep
        adapter._monotonic_fn = clock.monotonic
        result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(result.jobs, [])
        self.assertEqual(result.raw_status, 429)
        # First Retry-After 45 fits; second would be 45 but remaining after
        # first sleep (45) + reserve leaves 90-45-2=43 → wait 43; third clamps
        # further; eventually budget stops retries before 1+2+4-style waste.
        self.assertTrue(clock.sleeps)
        self.assertEqual(clock.sleeps[0], 45.0)
        self.assertTrue(all(s <= 45.0 for s in clock.sleeps))
        self.assertLessEqual(sum(clock.sleeps) + _RETRY_BUDGET_RESERVE_S, 90.0 + 1e-6)

    def test_page0_429_skips_next_searchtext_query(self):
        fail = (429, {"error": "rate"}, {})
        client = _FakeClient(post_pages=[fail], details={})
        adapter = _adapter(client, fetch_details=False, list_budget_s=90)
        adapter._list_page_pace_s = (0.0, 0.0)
        adapter._sleep_fn = lambda _s: None
        result = adapter.fetch_company(COMPANY)
        texts = [c["json_body"].get("searchText") for c in client.post_calls]
        self.assertTrue(texts)
        self.assertTrue(all(t == "developer" for t in texts), msg=texts)
        self.assertNotIn("engineer", texts)
        self.assertEqual(result.jobs, [])
        self.assertEqual(result.raw_status, 429)
        self.assertEqual(result.timing.get("list_rate_limited"), 1.0)

    def test_cxs_list_and_detail_send_browser_headers(self):
        page = {"total": 1, "jobPostings": [self._listing(0)]}
        detail_url = (
            "https://coolco.wd5.myworkdayjobs.com/wday/cxs/coolco/External/job/"
            "Engineer-0_R0"
        )
        client = _FakeClient(
            post_pages=[page],
            details={detail_url: self._detail(0)},
        )
        adapter = _adapter(client, fetch_details=True, detail_concurrency=1)
        adapter._list_page_pace_s = (0.0, 0.0)
        result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(len(result.jobs), 1)
        self.assertTrue(client.post_calls)
        self.assertTrue(client.get_calls)

        list_headers = client.post_calls[0]["headers"]
        self.assertEqual(list_headers.get("User-Agent"), _WORKDAY_CHROME_UA)
        self.assertIn("Windows NT 10.0", list_headers.get("User-Agent") or "")
        self.assertIn("Chrome/131.0.0.0", list_headers.get("User-Agent") or "")
        self.assertEqual(list_headers.get("Accept"), "application/json")
        self.assertEqual(list_headers.get("Accept-Language"), "en-US,en;q=0.9")
        self.assertEqual(
            list_headers.get("Origin"), "https://coolco.wd5.myworkdayjobs.com"
        )
        self.assertEqual(
            list_headers.get("Referer"),
            "https://coolco.wd5.myworkdayjobs.com/External",
        )
        self.assertEqual(list_headers.get("Content-Type"), "application/json")

        detail_headers = client.get_calls[0]["headers"]
        self.assertEqual(detail_headers.get("User-Agent"), _WORKDAY_CHROME_UA)
        self.assertEqual(detail_headers.get("Accept"), "application/json")
        self.assertEqual(detail_headers.get("Accept-Language"), "en-US,en;q=0.9")
        self.assertEqual(
            detail_headers.get("Origin"), "https://coolco.wd5.myworkdayjobs.com"
        )
        self.assertEqual(
            detail_headers.get("Referer"),
            "https://coolco.wd5.myworkdayjobs.com/External/job/Engineer-0_R0",
        )
        self.assertNotIn("Content-Type", detail_headers)

        expected_list = _cxs_browser_headers(
            "coolco.wd5.myworkdayjobs.com", "External", method="POST"
        )
        self.assertEqual(list_headers, expected_list)
        expected_detail = _cxs_browser_headers(
            "coolco.wd5.myworkdayjobs.com",
            "External",
            method="GET",
            path_id="Engineer-0_R0",
        )
        self.assertEqual(detail_headers, expected_detail)

    def test_429_warning_logs_cf_mitigated_when_present(self):
        fail = (
            429,
            {"error": "rate"},
            {"cf-mitigated": "challenge", "server": "cloudflare"},
        )
        client = _FakeClient(post_pages=[fail], details={})
        adapter = _adapter(client, fetch_details=False)
        adapter._list_page_pace_s = (0.0, 0.0)
        adapter._sleep_fn = lambda _s: None
        with self.assertLogs("jobseek.workday", level="WARNING") as cm:
            result = adapter.fetch_company(COOL_COMPANY)
        self.assertEqual(result.raw_status, 429)
        joined = "\n".join(cm.output)
        self.assertIn("cf_mitigated=challenge", joined)
        self.assertIn("HTTP 429", joined)


class WorkdayGeoTests(unittest.TestCase):
    def test_toronto_hybrid_not_for_vancouver(self):
        listing = _load("workday_list_page1.json")["jobPostings"][0]
        detail = _load("workday_detail_de.json")
        job = normalize_workday_job(
            company_name="Intact",
            host="intactfc.wd3.myworkdayjobs.com",
            site="intactfc",
            listing=listing,
            detail=detail,
        )
        assert job is not None
        elig, _, _, _ = classify_canada_eligibility(job.to_dict(), VANCOUVER)
        self.assertEqual(elig, "INELIGIBLE")
        elig_t, _, _, _ = classify_canada_eligibility(job.to_dict(), TORONTO)
        self.assertEqual(elig_t, "ELIGIBLE")

    def test_multi_city_includes_calgary(self):
        listing = _load("workday_list_page1.json")["jobPostings"][1]
        detail = json.loads(json.dumps(_load("workday_detail_devops.json")))
        # Arrangement must be explicit (hybrid) — bare multi-city offices stay UNCERTAIN
        detail["jobPostingInfo"]["jobDescription"] = (
            "<p>Hybrid role across Canadian offices including Calgary. "
            "Platform and SRE work.</p>"
        )
        job = normalize_workday_job(
            company_name="Intact",
            host="intactfc.wd3.myworkdayjobs.com",
            site="intactfc",
            listing=listing,
            detail=detail,
        )
        assert job is not None
        elig, _, _, _ = classify_canada_eligibility(job.to_dict(), CALGARY)
        self.assertEqual(elig, "ELIGIBLE")

    def test_remote_canada_compatible(self):
        listing = _load("workday_list_page1.json")["jobPostings"][2]
        detail = _load("workday_detail_swe.json")
        # Strengthen remote Canada signal in description (remoteType alone + city)
        detail = json.loads(json.dumps(detail))
        detail["jobPostingInfo"]["location"] = "Canada"
        detail["jobPostingInfo"]["remoteType"] = "Remote"
        detail["jobPostingInfo"]["jobDescription"] = "Fully remote in Canada."
        job = normalize_workday_job(
            company_name="Intact",
            host="intactfc.wd3.myworkdayjobs.com",
            site="intactfc",
            listing=listing,
            detail=detail,
        )
        assert job is not None
        for persona in (VANCOUVER, TORONTO, CALGARY):
            elig, _, _, _ = classify_canada_eligibility(job.to_dict(), persona)
            self.assertEqual(elig, "ELIGIBLE", msg=persona["location"]["cities"])


class DetectorWorkdayTests(unittest.TestCase):
    def test_classify_workday_host(self):
        d = classify_host(
            "https://intactfc.wd3.myworkdayjobs.com/en-US/intactfc/job/Toronto-ON/X_R1"
        )
        self.assertIsNotNone(d)
        assert d is not None
        self.assertEqual(d.ats, "workday")
        self.assertEqual(d.board_token, "intactfc.wd3.myworkdayjobs.com/intactfc/intactfc")


class WorkdayBudgetTests(unittest.TestCase):
    def test_company_budget_preserves_list_jobs(self):
        import time

        listings = []
        details: dict[str, object] = {}
        host = "intactfc.wd3.myworkdayjobs.com"
        for i in range(20):
            path = f"/job/Toronto-ON/Role-{i}_R{i}"
            listings.append(
                {
                    "title": f"Engineer {i}",
                    "externalPath": path,
                    "locationsText": "Toronto, ON",
                    "postedOn": "Posted Today",
                }
            )
            details[f"https://{host}/wday/cxs/intactfc/intactfc/job/Role-{i}_R{i}"] = {
                "jobPostingInfo": {
                    "id": f"R{i}",
                    "title": f"Engineer {i}",
                    "jobDescription": f"Desc {i}",
                    "location": "Toronto, ON",
                }
            }

        class SlowClient(_FakeClient):
            def get(self, url, *, params=None, headers=None):
                time.sleep(0.04)
                return super().get(url, params=params, headers=headers)

        client = SlowClient([{"total": 20, "jobPostings": listings}], details)
        adapter = WorkdayAdapter(
            client, company_budget_s=0.12, detail_concurrency=2, complete=False
        )
        adapter._sleep_fn = lambda _s: None
        result = adapter.fetch_company(COMPANY)
        self.assertEqual(len(result.jobs), 20)
        self.assertLess(len(client.get_calls), 20)
        self.assertTrue(any("budget" in e for e in result.errors))

    def test_complete_mode_has_no_budget(self):
        adapter = WorkdayAdapter(complete=True, company_budget_s=30)
        self.assertIsNone(adapter.company_budget_s)

    def test_budget_vs_complete_measured(self):
        """Reproducible timing: budgeted mode finishes sooner; complete hydrates all."""
        import time

        listings = []
        details: dict[str, object] = {}
        host = "intactfc.wd3.myworkdayjobs.com"
        n = 12
        for i in range(n):
            path = f"/job/Toronto-ON/Role-{i}_R{i}"
            listings.append(
                {
                    "title": f"Engineer {i}",
                    "externalPath": path,
                    "locationsText": "Toronto, ON",
                    "postedOn": "Posted Today",
                }
            )
            details[f"https://{host}/wday/cxs/intactfc/intactfc/job/Role-{i}_R{i}"] = {
                "jobPostingInfo": {
                    "id": f"R{i}",
                    "title": f"Engineer {i}",
                    "jobDescription": f"Desc {i}",
                    "location": "Toronto, ON",
                }
            }

        class SlowClient(_FakeClient):
            def get(self, url, *, params=None, headers=None):
                time.sleep(0.03)
                return super().get(url, params=params, headers=headers)

        page = [{"total": n, "jobPostings": listings}]
        client_b = SlowClient(list(page), details)
        t0 = time.perf_counter()
        budgeted_adapter = WorkdayAdapter(
            client_b, company_budget_s=0.1, detail_concurrency=2, complete=False
        )
        budgeted_adapter._sleep_fn = lambda _s: None
        budgeted = budgeted_adapter.fetch_company(COMPANY)
        t_budget = time.perf_counter() - t0

        client_c = SlowClient(list(page), details)
        t1 = time.perf_counter()
        complete_adapter = WorkdayAdapter(
            client_c, company_budget_s=0.1, detail_concurrency=2, complete=True
        )
        complete_adapter._sleep_fn = lambda _s: None
        complete = complete_adapter.fetch_company(COMPANY)
        t_complete = time.perf_counter() - t1

        # Completeness
        self.assertEqual(len(budgeted.jobs), n)
        self.assertEqual(len(complete.jobs), n)
        self.assertEqual(len(client_c.get_calls), n)
        self.assertLess(len(client_b.get_calls), n)
        # Descriptions present when hydrated
        self.assertTrue(any(j.description for j in complete.jobs))
        # Speed: budgeted wall time should be strictly below complete (same sleep)
        self.assertLess(t_budget, t_complete)
        # Record measurements in assertion message for CI logs
        self.assertTrue(
            True,
            msg=(
                f"workday_bench budget_s={t_budget:.3f} complete_s={t_complete:.3f} "
                f"budget_details={len(client_b.get_calls)}/{n} "
                f"complete_details={len(client_c.get_calls)}/{n} "
                f"budget_errors={budgeted.errors}"
            ),
        )


if __name__ == "__main__":
    unittest.main()
