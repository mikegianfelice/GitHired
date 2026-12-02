"""Large-tenant serial pacing + list-budget floor (mocked HTTP)."""

from __future__ import annotations

import json
import unittest

from jobseek.adapters.workday import (
    WorkdayAdapter,
    _LARGE_LIST_TENANTS,
    _LARGE_TENANT_LIST_BUDGET_S,
)
from jobseek.http_client import HttpResponse, workday_http_client


class _FakeClient:
    def __init__(self, post_pages: list):
        self.post_pages = list(post_pages)
        self._last = None
        self.post_calls = []

    def post(self, url, *, json_body=None, headers=None):
        self.post_calls.append({"url": url, "json_body": json_body})
        if self.post_pages:
            payload = self.post_pages.pop(0)
            self._last = payload
        else:
            payload = self._last or {"total": 0, "jobPostings": []}
        if isinstance(payload, tuple):
            status, body = payload[0], payload[1]
            return HttpResponse(status, json.dumps(body), url)
        return HttpResponse(200, json.dumps(payload), url)

    def get(self, url, *, params=None, headers=None):
        return HttpResponse(404, '{"error":"missing"}', url)


def _listing(i: int = 0) -> dict:
    return {
        "title": f"Engineer {i}",
        "externalPath": f"/job/Toronto-ON/Engineer-{i}_R{i}",
        "locationsText": "Toronto, ON",
        "postedOn": "Posted Today",
    }


class TestWorkdaySerialMode(unittest.TestCase):
    def test_large_tenant_list_budget_constant_is_180(self):
        self.assertEqual(_LARGE_TENANT_LIST_BUDGET_S, 180.0)
        self.assertIn("cibc", _LARGE_LIST_TENANTS)
        self.assertIn("td", _LARGE_LIST_TENANTS)

    def test_large_tenant_raises_configured_budget_to_180(self):
        page = {"total": 1, "jobPostings": [_listing(0)]}
        # CIBC is a large bank tenant; workflow overlay may pass 90s.
        client = _FakeClient([page, page])  # developer + engineer queries
        adapter = WorkdayAdapter(
            client=client,  # type: ignore[arg-type]
            fetch_details=False,
            list_page_concurrency=3,
            list_budget_s=90,
        )
        adapter._sleep_fn = lambda _s: None
        self.assertEqual(adapter.list_budget_s, 90.0)
        company = {
            "name": "CIBC",
            "ats": "workday",
            "board_token": "cibc.wd3.myworkdayjobs.com/cibc/cibc",
        }
        result = adapter.fetch_company(company)
        self.assertEqual(adapter.list_budget_s, _LARGE_TENANT_LIST_BUDGET_S)
        self.assertEqual(adapter.list_budget_s, 180.0)
        self.assertEqual(adapter.list_page_concurrency, 1)
        # Partial/full success still kept; not a failure board.
        self.assertEqual(result.raw_status, 200)
        self.assertEqual(len(result.jobs), 1)

    def test_large_tenant_later_retry_pass_also_caps_at_180(self):
        # Discover later-retry clones a fresh adapter from the template (still
        # configured at 90s) and calls fetch_company again — same floor applies.
        page = {"total": 1, "jobPostings": [_listing(0)]}
        budgets: list[float] = []
        for _ in range(2):
            client = _FakeClient([page])  # TD uses empty searchText only
            adapter = WorkdayAdapter(
                client=client,  # type: ignore[arg-type]
                fetch_details=False,
                list_budget_s=90,
            )
            adapter._sleep_fn = lambda _s: None
            company = {
                "name": "TD",
                "ats": "workday",
                "board_token": "td.wd3.myworkdayjobs.com/td/TD",
            }
            result = adapter.fetch_company(company)
            budgets.append(float(adapter.list_budget_s or 0))
            self.assertEqual(result.raw_status, 200)
        self.assertEqual(budgets, [180.0, 180.0])
        self.assertEqual(budgets[0], _LARGE_TENANT_LIST_BUDGET_S)

    def test_non_bank_tenant_keeps_configured_list_budget(self):
        page = {"total": 1, "jobPostings": [_listing(0)]}
        client = _FakeClient([page])
        adapter = WorkdayAdapter(
            client=client,  # type: ignore[arg-type]
            fetch_details=False,
            list_budget_s=90,
        )
        adapter._sleep_fn = lambda _s: None
        company = {
            "name": "CoolCo",
            "ats": "workday",
            "board_token": "coolco.wd5.myworkdayjobs.com/coolco/External",
        }
        result = adapter.fetch_company(company)
        self.assertEqual(adapter.list_budget_s, 90.0)
        self.assertNotEqual(adapter.list_budget_s, _LARGE_TENANT_LIST_BUDGET_S)
        self.assertEqual(result.raw_status, 200)
        self.assertEqual(len(result.jobs), 1)

    def test_legacy_inline_heuristic_matches_constant(self):
        # Kept as a smoke check that the old serial-mode test shape still aligns
        # with the shared constant (no more 1800 floor).
        adapter = WorkdayAdapter(
            client=workday_http_client(), list_page_concurrency=3, list_budget_s=120
        )
        tenant = "rbc"
        self.assertEqual(adapter.list_page_concurrency, 3)
        self.assertEqual(adapter.list_budget_s, 120)
        if tenant.lower() in _LARGE_LIST_TENANTS:
            adapter.list_page_concurrency = 1
            if (
                adapter.list_budget_s is None
                or adapter.list_budget_s < _LARGE_TENANT_LIST_BUDGET_S
            ):
                adapter.list_budget_s = float(_LARGE_TENANT_LIST_BUDGET_S)
        self.assertEqual(adapter.list_page_concurrency, 1)
        self.assertEqual(adapter.list_budget_s, 180.0)


if __name__ == "__main__":
    unittest.main()
