"""Amazon.jobs search.json adapter tests (recorded fixtures, no live network)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from jobseek.adapters.amazon import (
    AmazonAdapter,
    build_search_url,
    location_from_job,
    normalize_amazon_job,
)
from jobseek.adapters.detector import classify_host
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


class AmazonAdapterTests(unittest.TestCase):
    def test_build_search_url_filters_canada(self):
        url = build_search_url(offset=0, result_limit=100, country="CAN")
        self.assertIn("country=CAN", url)
        self.assertIn("search.json", url)

    def test_location_from_locations_json(self):
        item = {
            "locations": [
                json.dumps(
                    {
                        "normalizedCityName": "Toronto",
                        "normalizedStateName": "Ontario",
                        "normalizedCountryName": "Canada",
                        "type": "ONSITE",
                    }
                )
            ]
        }
        loc = location_from_job(item)
        self.assertIsNotNone(loc)
        assert loc is not None
        self.assertIn("Toronto", loc)
        self.assertIn("Canada", loc)

    def test_normalize_builds_apply_url(self):
        item = _payload("amazon_search_page1.json")["jobs"][0]
        raw = normalize_amazon_job(company_name="Amazon", item=item)
        self.assertIsNotNone(raw)
        assert raw is not None
        self.assertTrue(raw.url.startswith("https://www.amazon.jobs/"))
        self.assertEqual(raw.apply_url, raw.url)
        self.assertEqual(raw.ats_provider, "amazon")
        self.assertTrue(raw.description_complete)

    def test_paginates_recorded_pages(self):
        page1 = _payload("amazon_search_page1.json")
        page2 = _payload("amazon_search_page2.json")
        client = _ScriptedClient(
            [
                HttpResponse(200, json.dumps(page1), "https://www.amazon.jobs/en/search.json"),
                HttpResponse(200, json.dumps(page2), "https://www.amazon.jobs/en/search.json"),
            ]
        )
        adapter = AmazonAdapter(client=client, page_size=2)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Amazon",
                "ats": "amazon",
                "board_token": "amazon",
                "amazon_country": "CAN",
                "amazon_page_size": 2,
            }
        )
        self.assertEqual(result.raw_status, 200)
        self.assertTrue(result.listing_complete)
        self.assertEqual(len(result.jobs), 4)
        self.assertEqual(result.list_pages, 2)
        self.assertEqual(len(client.get_calls), 2)

    def test_stops_on_429_without_retry_loop(self):
        client = _ScriptedClient(
            [HttpResponse(429, "rate limited", "https://www.amazon.jobs/en/search.json")]
        )
        adapter = AmazonAdapter(client=client)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {"name": "Amazon", "board_token": "amazon", "amazon_country": "CAN"}
        )
        self.assertEqual(result.raw_status, 429)
        self.assertFalse(result.listing_complete)
        self.assertEqual(result.jobs, [])
        self.assertEqual(len(client.get_calls), 1)
        self.assertTrue(any("429" in e or "challenge" in e for e in result.errors))

    def test_detector_amazon_host(self):
        det = classify_host("https://www.amazon.jobs/en/locations/toronto-canada")
        self.assertIsNotNone(det)
        assert det is not None
        self.assertEqual(det.ats, "amazon")
        self.assertEqual(det.board_token, "amazon")

    def test_adapter_registered(self):
        from jobseek.discover import ADAPTERS

        self.assertIn("amazon", ADAPTERS)


if __name__ == "__main__":
    unittest.main()
