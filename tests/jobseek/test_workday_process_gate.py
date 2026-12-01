"""Process-wide Workday company-list gate (concurrency 2 must still serialize)."""

from __future__ import annotations

import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed

from jobseek.adapters.workday import (
    WorkdayAdapter,
    workday_company_list_inflight,
    workday_http_inflight,
)
from jobseek.http_client import HttpResponse


class _SlowListClient:
    """Scripted list client that holds the HTTP call open briefly."""

    def __init__(self, hold_s: float = 0.05):
        self.hold_s = hold_s
        self.post_calls = 0
        self.lock = threading.Lock()
        self.max_http_seen = 0

    def post(self, url, *, json_body=None, headers=None):
        with self.lock:
            self.post_calls += 1
        # Observe HTTP gate while blocked inside post (gate wraps this call).
        time.sleep(self.hold_s)
        with self.lock:
            self.max_http_seen = max(self.max_http_seen, workday_http_inflight())
        body = {
            "total": 1,
            "jobPostings": [
                {
                    "title": "Software Engineer",
                    "externalPath": "/job/Toronto/Software-Engineer_R1",
                    "locationsText": "Toronto, ON",
                    "bulletFields": ["R1"],
                }
            ],
        }
        return HttpResponse(200, json.dumps(body), url)

    def get(self, *a, **k):
        return HttpResponse(404, "{}", "")


def _cool_company(name: str, tenant: str) -> dict:
    return {
        "name": name,
        "ats": "workday",
        "board_token": f"{tenant}.wd5.myworkdayjobs.com/{tenant}/External",
    }


class WorkdayProcessGateTests(unittest.TestCase):
    def test_two_companies_cannot_list_concurrently_under_pool_of_two(self):
        """Even with two workers, company-list inflight never exceeds 1."""
        client_a = _SlowListClient(hold_s=0.08)
        client_b = _SlowListClient(hold_s=0.08)
        adapter_a = WorkdayAdapter(
            client_a,  # type: ignore[arg-type]
            fetch_details=False,
            list_page_concurrency=2,
            list_budget_s=60,
        )
        adapter_b = WorkdayAdapter(
            client_b,  # type: ignore[arg-type]
            fetch_details=False,
            list_page_concurrency=2,
            list_budget_s=60,
        )
        adapter_a._sleep_fn = lambda _s: None
        adapter_b._sleep_fn = lambda _s: None

        max_company_inflight = 0
        lock = threading.Lock()
        started = threading.Barrier(2)

        def _run(adapter: WorkdayAdapter, company: dict, client: _SlowListClient):
            nonlocal max_company_inflight
            started.wait(timeout=5)
            # Sample inflight while the peer may also be entering.
            def _watch():
                nonlocal max_company_inflight
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    with lock:
                        max_company_inflight = max(
                            max_company_inflight, workday_company_list_inflight()
                        )
                    time.sleep(0.005)

            watcher = threading.Thread(target=_watch, daemon=True)
            watcher.start()
            result = adapter.fetch_company(company)
            watcher.join(timeout=3)
            return result

        companies = [
            (_cool_company("CoolA", "coola"), adapter_a, client_a),
            (_cool_company("CoolB", "coolb"), adapter_b, client_b),
        ]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [
                pool.submit(_run, ad, co, cl) for co, ad, cl in companies
            ]
            results = [f.result(timeout=10) for f in as_completed(futs)]

        self.assertEqual(len(results), 2)
        self.assertTrue(all(r.jobs for r in results))
        self.assertEqual(max_company_inflight, 1)
        # HTTP gate: while one post holds, inflight should be 1 (never 2).
        self.assertEqual(max(client_a.max_http_seen, client_b.max_http_seen), 1)
        self.assertEqual(workday_company_list_inflight(), 0)
        self.assertEqual(workday_http_inflight(), 0)

    def test_hot_intact_uses_developer_engineer_queries(self):
        seen: list[str] = []

        class _Capture:
            def post(self, url, *, json_body=None, headers=None):
                seen.append(str((json_body or {}).get("searchText") or ""))
                body = {"total": 1, "jobPostings": [
                    {
                        "title": "AI Developer Specialist",
                        "externalPath": "/job/Toronto/AI-Specialist_R156363",
                        "locationsText": "Toronto, ON",
                        "bulletFields": ["R156363"],
                    }
                ]}
                return HttpResponse(200, json.dumps(body), url)

            def get(self, *a, **k):
                return HttpResponse(404, "{}", "")

        adapter = WorkdayAdapter(
            _Capture(),  # type: ignore[arg-type]
            fetch_details=False,
            list_budget_s=60,
        )
        adapter._sleep_fn = lambda _s: None
        result = adapter.fetch_company(
            {
                "name": "Intact",
                "ats": "workday",
                "board_token": "intactfc.wd3.myworkdayjobs.com/intactfc/intactfc",
            }
        )
        self.assertTrue(result.jobs)
        self.assertEqual(set(seen), {"developer", "engineer"})
        self.assertTrue(
            any("AI Developer Specialist" in (j.title or "") for j in result.jobs)
        )


if __name__ == "__main__":
    unittest.main()
