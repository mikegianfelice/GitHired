"""Teamtailor jobs.json adapter tests (recorded fixtures, no live network)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from jobseek.adapters.detector import classify_host
from jobseek.adapters.teamtailor import (
    TeamtailorAdapter,
    jobs_feed_url,
    normalize_teamtailor_job,
    parse_teamtailor_host,
)
from jobseek.http_client import HttpResponse

FIXTURES = Path(__file__).parent / "fixtures"


def _payload(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class _ScriptedClient:
    def __init__(self, responses: list[HttpResponse]):
        self.responses = list(responses)
        self.get_calls: list[str] = []

    def get(self, url, *, params=None, headers=None):
        self.get_calls.append(url)
        if not self.responses:
            return HttpResponse(500, "{}", url)
        return self.responses.pop(0)


class TeamtailorAdapterTests(unittest.TestCase):
    def test_parse_host_from_board_token(self):
        self.assertEqual(
            parse_teamtailor_host({"board_token": "vention.na"}),
            "vention.na.teamtailor.com",
        )
        self.assertEqual(
            jobs_feed_url("vention.na.teamtailor.com"),
            "https://vention.na.teamtailor.com/jobs.json",
        )

    def test_normalize_keeps_canada_drops_other(self):
        items = _payload("teamtailor_vention_jobs.json")["items"]
        ca = None
        other = None
        for item in items:
            raw_ca = normalize_teamtailor_job(
                company_name="Vention", item=item, require_canada=True
            )
            raw_all = normalize_teamtailor_job(
                company_name="Vention", item=item, require_canada=False
            )
            if raw_ca is not None and ca is None:
                ca = raw_ca
            if raw_all is not None and raw_ca is None and other is None:
                other = raw_all
        self.assertIsNotNone(ca)
        assert ca is not None
        self.assertEqual(ca.ats_provider, "teamtailor")
        self.assertTrue(ca.url.startswith("https://vention.na.teamtailor.com/"))
        self.assertEqual(ca.apply_url, ca.url)
        self.assertIsNotNone(other)

    def test_fetch_company_filters_canada(self):
        payload = _payload("teamtailor_vention_jobs.json")
        client = _ScriptedClient(
            [
                HttpResponse(
                    200,
                    json.dumps(payload),
                    "https://vention.na.teamtailor.com/jobs.json",
                )
            ]
        )
        adapter = TeamtailorAdapter(client=client)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Vention",
                "ats": "teamtailor",
                "board_token": "vention.na",
                "teamtailor_require_canada": True,
            }
        )
        self.assertEqual(result.raw_status, 200)
        self.assertTrue(result.listing_complete)
        self.assertTrue(result.jobs)
        # Fixture includes a non-CA item that must be dropped.
        self.assertLess(len(result.jobs), len(payload["items"]))
        self.assertTrue(all(j.description_complete for j in result.jobs))

    def test_stops_on_429(self):
        client = _ScriptedClient(
            [
                HttpResponse(
                    429, "slow down", "https://vention.na.teamtailor.com/jobs.json"
                )
            ]
        )
        adapter = TeamtailorAdapter(client=client)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {"name": "Vention", "board_token": "vention.na"}
        )
        self.assertEqual(result.raw_status, 429)
        self.assertFalse(result.listing_complete)
        self.assertEqual(result.jobs, [])
        self.assertEqual(len(client.get_calls), 1)

    def test_detector_teamtailor_host(self):
        det = classify_host("https://vention.na.teamtailor.com/jobs")
        self.assertIsNotNone(det)
        assert det is not None
        self.assertEqual(det.ats, "teamtailor")
        self.assertEqual(det.board_token, "vention.na")

    def test_adapter_registered(self):
        from jobseek.discover import ADAPTERS

        self.assertIn("teamtailor", ADAPTERS)


if __name__ == "__main__":
    unittest.main()
