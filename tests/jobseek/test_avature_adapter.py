"""Avature SearchJobs HTML adapter tests (recorded fixtures, no live network)."""

from __future__ import annotations

import unittest
from pathlib import Path

from jobseek.adapters.avature import (
    AvatureAdapter,
    build_search_url,
    parse_avature_base,
    parse_listing_articles,
    parse_total,
)
from jobseek.adapters.detector import classify_host, detect_from_html
from jobseek.http_client import HttpResponse

FIXTURES = Path(__file__).parent / "fixtures"


def _html(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class _ScriptedClient:
    def __init__(self, responses: list[HttpResponse]):
        self.responses = list(responses)
        self.get_calls: list[str] = []

    def get(self, url, *, params=None, headers=None):
        self.get_calls.append(url)
        if not self.responses:
            return HttpResponse(500, "", url)
        return self.responses.pop(0)


class AvatureAdapterTests(unittest.TestCase):
    def test_parse_base_trims_to_careers(self):
        base = parse_avature_base(
            {"careers_url": "https://jobs.ea.com/en_US/careers/SearchJobs/?x=1"}
        )
        self.assertEqual(base, "https://jobs.ea.com/en_US/careers")

    def test_build_search_url_includes_canada_query(self):
        url = build_search_url(
            "https://jobs.ea.com/en_US/careers",
            job_offset=20,
            page_size=20,
            search="Canada",
        )
        self.assertIn("jobOffset=20", url)
        self.assertIn("search=Canada", url)

    def test_parse_articles_and_total(self):
        html = _html("avature_ea_search_canada_page1.html")
        self.assertEqual(parse_total(html), 153)
        rows = parse_listing_articles(html)
        self.assertGreaterEqual(len(rows), 1)
        self.assertTrue(rows[0]["url"].startswith("https://jobs.ea.com/"))
        self.assertIn("Canada", rows[0]["location"])

    def test_fetch_filters_non_canada_locations(self):
        # Inject a US location article into the fixture body.
        html = _html("avature_ea_search_canada_page1.html")
        us_article = """
        <article class="article article--result article--non-toggle" id="article--us">
          <h3><a class="link link_result"
            href="https://jobs.ea.com/en_US/careers/JobDetail/US-Only-Engineer/999001">
            US Only Engineer</a></h3>
          <span class="list-item-location">Redwood City, United States of America</span>
          <span class="list-item-id">Role ID 999001</span>
        </article>
        """
        html = html.replace("</div>\n</body>", us_article + "</div>\n</body>")
        # Short page → completes after one request.
        html = html.replace("of 153", "of 3")
        client = _ScriptedClient(
            [HttpResponse(200, html, "https://jobs.ea.com/en_US/careers/SearchJobs/")]
        )
        adapter = AvatureAdapter(client=client)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Electronic Arts",
                "ats": "avature",
                "careers_url": "https://jobs.ea.com/en_US/careers",
                "avature_search": "Canada",
                "avature_require_canada_location": True,
            }
        )
        self.assertEqual(result.raw_status, 200)
        self.assertTrue(result.listing_complete)
        self.assertTrue(result.jobs)
        self.assertTrue(all("Canada" in (j.location_raw or "") for j in result.jobs))
        self.assertTrue(all(j.ats_provider == "avature" for j in result.jobs))
        self.assertTrue(all(j.apply_url == j.url for j in result.jobs))
        self.assertFalse(any(j.ats_job_id == "999001" for j in result.jobs))

    def test_stops_on_challenge_html(self):
        body = "<html><title>Just a moment...</title><div>cf-browser-verification</div></html>"
        client = _ScriptedClient(
            [HttpResponse(403, body, "https://jobs.ea.com/en_US/careers/SearchJobs/")]
        )
        adapter = AvatureAdapter(client=client)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Electronic Arts",
                "careers_url": "https://jobs.ea.com/en_US/careers",
            }
        )
        self.assertEqual(result.raw_status, 403)
        self.assertFalse(result.listing_complete)
        self.assertEqual(result.jobs, [])
        self.assertEqual(len(client.get_calls), 1)

    def test_detector_jobs_ea(self):
        det = classify_host("https://jobs.ea.com/en_US/careers")
        self.assertIsNotNone(det)
        assert det is not None
        self.assertEqual(det.ats, "avature")

    def test_detector_from_avature_html(self):
        html = _html("avature_ea_search_canada_page1.html")
        # Ensure marker present for detect_from_html path.
        html = "avacdn.net\n" + html
        det = detect_from_html(html, "https://jobs.ea.com/en_US/careers")
        self.assertIsNotNone(det)
        assert det is not None
        self.assertEqual(det.ats, "avature")

    def test_adapter_registered(self):
        from jobseek.discover import ADAPTERS

        self.assertIn("avature", ADAPTERS)


if __name__ == "__main__":
    unittest.main()
