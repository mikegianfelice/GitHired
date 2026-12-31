"""Sitemap/RSS adapters: SuccessFactors, Eightfold, Phenom (fixtures only)."""

from __future__ import annotations

import unittest
from pathlib import Path

from jobseek.adapters.eightfold import EightfoldAdapter
from jobseek.adapters.phenom import PhenomAdapter
from jobseek.adapters.sitemap_common import (
    RobotsRules,
    extract_json_ld_jobpostings,
    extract_microdata_jobposting,
    has_noindex,
    iter_rss_items_from_chunks,
    iter_sitemap_urls_from_chunks,
    locations_from_jobposting,
    slug_matches_tracks,
)
from jobseek.adapters.successfactors_html import SuccessFactorsHtmlAdapter
from jobseek.adapters.successfactors_rss import SuccessFactorsRssAdapter
from jobseek.config_loader import load_search
from jobseek.http_client import HttpResponse

FIXTURES = Path(__file__).parent / "fixtures"


def _bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class _FakePolite:
    def __init__(self, *, stream: bytes | None = None, pages: dict[str, str] | None = None):
        self.stopped_reason = None
        self._stream = stream
        self._pages = pages or {}
        self.get_calls: list[str] = []

    def fetch_robots(self, origin: str) -> RobotsRules:
        return RobotsRules(raw="User-agent: *\nAllow: /\n")

    def allowed(self, url: str) -> bool:
        return "/services/" not in url and "/talentcommunity/" not in url

    def stream_bytes(self, url: str, *, headers=None):
        if self._stream is None:
            return
        yield self._stream

    def get(self, url: str, *, headers=None):
        self.get_calls.append(url)
        body = self._pages.get(url)
        if body is None:
            # fuzzy match by path tail
            for key, val in self._pages.items():
                if key in url or url in key:
                    body = val
                    break
        if body is None:
            return HttpResponse(404, "", url)
        return HttpResponse(200, body, url)


class SitemapCommonTests(unittest.TestCase):
    def test_robots_disallow_services(self):
        rules = RobotsRules.parse(
            "User-agent: *\nDisallow: /services/\nAllow: /sitemap.xml\n"
        )
        self.assertFalse(rules.allowed("https://jobs.example.com/services/job/search"))
        self.assertTrue(rules.allowed("https://jobs.example.com/sitemap.xml"))

    def test_stream_rss_and_ignore_us(self):
        items = list(iter_rss_items_from_chunks(iter([_bytes("sf_rss_rogers_sample.xml")])))
        self.assertEqual(len(items), 2)
        self.assertIn("Toronto", items[0].location or "")

    def test_json_ld_nested_country(self):
        html = _text("eightfold_job_vancouver.html")
        jobs = extract_json_ld_jobpostings(html)
        self.assertEqual(len(jobs), 1)
        loc, has_ca = locations_from_jobposting(jobs[0])
        self.assertTrue(has_ca)
        self.assertIn("Vancouver", loc or "")

    def test_noindex_detection(self):
        self.assertTrue(has_noindex(_text("eightfold_job_noindex.html")))
        self.assertFalse(has_noindex(_text("eightfold_job_vancouver.html")))

    def test_microdata(self):
        jp = extract_microdata_jobposting(_text("sf_html_telus_job.html"))
        self.assertIsNotNone(jp)
        assert jp is not None
        self.assertIn("Software Engineer", jp["title"])
        loc, has_ca = locations_from_jobposting(jp)
        self.assertTrue(has_ca)

    def test_slug_track_prefilter(self):
        cfg = load_search()
        url = (
            "https://apply.careers.microsoft.com/careers/job/"
            "1970-senior-software-engineer-canada-british-columbia-vancouver"
        )
        self.assertTrue(slug_matches_tracks(url, cfg))
        sales = (
            "https://apply.careers.microsoft.com/careers/job/"
            "111-sales-lead-canada-ontario-toronto"
        )
        self.assertFalse(slug_matches_tracks(sales, cfg))


class SuccessFactorsRssTests(unittest.TestCase):
    def test_filters_canada_and_ignores_bare_salary(self):
        polite = _FakePolite(stream=_bytes("sf_rss_rogers_sample.xml"))
        adapter = SuccessFactorsRssAdapter(polite=polite)  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Rogers",
                "sitemap_url": "https://jobs.rogers.com/sitemap.xml",
                "sf_require_canada": True,
            }
        )
        self.assertTrue(result.listing_complete)
        self.assertEqual(len(result.jobs), 1)
        job = result.jobs[0]
        self.assertEqual(job.ats_provider, "successfactors_rss")
        self.assertTrue(job.description_complete)
        self.assertIn("Toronto", job.location_raw or "")
        # Description states CAD pay → salary may be extracted; bare g:salary=100 must not win alone.
        self.assertNotEqual(job.salary_raw, "100")
        if job.salary_min is not None:
            self.assertGreater(job.salary_min, 1000)

    def test_adapter_registered(self):
        from jobseek.discover import ADAPTERS

        self.assertIn("successfactors_rss", ADAPTERS)


class EightfoldTests(unittest.TestCase):
    def test_fetches_indexable_skips_noindex(self):
        job_url = (
            "https://apply.careers.microsoft.com/careers/job/"
            "1970393557139706-senior-software-engineer-canada-british-columbia-vancouver"
            "?domain=microsoft.com"
        )
        polite = _FakePolite(
            stream=_bytes("eightfold_sitemap_sample.xml"),
            pages={
                job_url: _text("eightfold_job_vancouver.html"),
            },
        )
        adapter = EightfoldAdapter(polite=polite, search_cfg=load_search())  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Microsoft",
                "sitemap_url": (
                    "https://apply.careers.microsoft.com/careers/sitemap.xml"
                    "?domain=microsoft.com"
                ),
            }
        )
        self.assertTrue(result.listing_complete)
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(result.jobs[0].title, "Senior Software Engineer")
        self.assertTrue(result.jobs[0].description_complete)

    def test_noindex_page_skipped(self):
        job_url = (
            "https://apply.careers.microsoft.com/careers/job/"
            "1970393557139706-senior-software-engineer-canada-british-columbia-vancouver"
            "?domain=microsoft.com"
        )
        polite = _FakePolite(
            stream=_bytes("eightfold_sitemap_sample.xml"),
            pages={job_url: _text("eightfold_job_noindex.html")},
        )
        adapter = EightfoldAdapter(polite=polite, search_cfg=load_search())  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Microsoft",
                "sitemap_url": (
                    "https://apply.careers.microsoft.com/careers/sitemap.xml"
                    "?domain=microsoft.com"
                ),
            }
        )
        self.assertEqual(result.jobs, [])
        self.assertEqual(result.timing.get("skipped_noindex"), 1.0)

    def test_adapter_registered(self):
        from jobseek.discover import ADAPTERS

        self.assertIn("eightfold", ADAPTERS)


class PhenomTests(unittest.TestCase):
    def test_fetches_canada_job(self):
        job_url = "https://jobs.bell.ca/ca/en/job/433794/Senior-Software-Engineer"
        polite = _FakePolite(
            stream=_bytes("phenom_sitemap_sample.xml"),
            pages={job_url: _text("phenom_bell_job.html")},
        )
        adapter = PhenomAdapter(polite=polite, search_cfg=load_search())  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "Bell",
                "sitemap_url": "https://jobs.bell.ca/ca/en/sitemap.xml",
                "phenom_require_canada": True,
            }
        )
        self.assertTrue(result.listing_complete)
        self.assertEqual(len(result.jobs), 1)
        self.assertIn("Software Engineer", result.jobs[0].title)
        self.assertIn("Canada", result.jobs[0].location_raw or "")

    def test_adapter_registered(self):
        from jobseek.discover import ADAPTERS

        self.assertIn("phenom", ADAPTERS)


class SuccessFactorsHtmlTests(unittest.TestCase):
    def test_microdata_and_dedupe(self):
        job_url = (
            "https://careers.telus.com/job/"
            "Montréal-Senior-Software-Engineer-QC/608757417/"
        )
        polite = _FakePolite(
            stream=_bytes("sf_html_sitemap_sample.xml"),
            pages={job_url: _text("sf_html_telus_job.html")},
        )
        adapter = SuccessFactorsHtmlAdapter(
            polite=polite, search_cfg=load_search()
        )  # type: ignore[arg-type]
        result = adapter.fetch_company(
            {
                "name": "TELUS",
                "sitemap_url": "https://careers.telus.com/sitemap.xml",
                "sf_prefilter_tracks": True,
            }
        )
        self.assertTrue(result.listing_complete)
        self.assertEqual(len(result.jobs), 1)
        self.assertIn("Software Engineer", result.jobs[0].title)

        # Dedupe against sibling title
        polite2 = _FakePolite(
            stream=_bytes("sf_html_sitemap_sample.xml"),
            pages={job_url: _text("sf_html_telus_job.html")},
        )
        adapter2 = SuccessFactorsHtmlAdapter(
            polite=polite2, search_cfg=load_search()
        )  # type: ignore[arg-type]
        result2 = adapter2.fetch_company(
            {
                "name": "TELUS",
                "sitemap_url": "https://careers.telus.com/sitemap.xml",
            },
            known_titles={"Senior Software Engineer"},
        )
        self.assertEqual(result2.jobs, [])

    def test_adapter_registered(self):
        from jobseek.discover import ADAPTERS

        self.assertIn("successfactors_html", ADAPTERS)


if __name__ == "__main__":
    unittest.main()
