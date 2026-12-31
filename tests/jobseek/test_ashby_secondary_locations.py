"""Ashby secondaryLocations must surface Canada eligibility honestly."""

from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock

from jobseek.adapters.ashby import (
    AshbyAdapter,
    _annotate_location_arrangement,
    _location,
    _location_suggests_canada,
    _location_suggests_usa,
)
from jobseek.filters.location import classify_canada_eligibility
from jobseek.http_client import HttpResponse
from jobseek.public_shortlist.export import PUBLIC_SEARCH


def _client(payload, status=200, url="https://api.ashbyhq.com/posting-api/job-board/x"):
    client = MagicMock()
    text = payload if isinstance(payload, str) else json.dumps(payload)
    client.get.return_value = HttpResponse(status, text, url)
    return client


def clickhouse_cloud_infra() -> dict:
    """Live-shaped ClickHouse posting: US primary + Toronto secondary."""
    return {
        "id": "ch-cloud",
        "title": "Senior Software Engineer - Cloud Infrastructure",
        "jobUrl": "https://jobs.ashbyhq.com/clickhouse/ch-cloud",
        "applyUrl": "https://jobs.ashbyhq.com/clickhouse/ch-cloud/application",
        "isListed": True,
        "isRemote": True,
        "workplaceType": "Remote",
        "location": "United States",
        "address": {
            "postalAddress": {
                "addressRegion": "CA",
                "addressCountry": "United States",
                "addressLocality": "San Francisco",
            }
        },
        "secondaryLocations": [
            {
                "location": "Canada",
                "address": {
                    "postalAddress": {
                        "addressRegion": "Ontario",
                        "addressCountry": "Canada",
                        "addressLocality": "Toronto",
                    }
                },
            }
        ],
        "descriptionPlain": "Build cloud infrastructure.",
    }


def render_us_primary_canada_secondary() -> dict:
    """Render-shaped: Remote: United States + Remote: Canada secondary."""
    return {
        "id": "render-swe",
        "title": "Software Engineer, Product (all levels)",
        "jobUrl": "https://jobs.ashbyhq.com/render/render-swe",
        "applyUrl": "https://jobs.ashbyhq.com/render/render-swe/application",
        "isListed": True,
        "isRemote": True,
        "workplaceType": "Remote",
        "location": "Remote: United States",
        "secondaryLocations": [
            {
                "location": "Remote: Canada",
                "address": {"postalAddress": {"addressCountry": "Canada"}},
            }
        ],
        "descriptionPlain": "Product engineering.",
    }


class AshbySecondaryLocationTests(unittest.TestCase):
    def test_clickhouse_secondary_canada_label(self):
        loc = _location(clickhouse_cloud_infra())
        self.assertEqual(loc, "Toronto, ON (also United States)")
        self.assertTrue(_location_suggests_canada(loc))
        self.assertFalse(_location_suggests_usa(loc))

    def test_render_remote_canada_secondary_label(self):
        loc = _location(render_us_primary_canada_secondary())
        self.assertEqual(loc, "Canada (also United States)")
        self.assertTrue(_location_suggests_canada(loc))
        self.assertFalse(_location_suggests_usa(loc))

    def test_remote_wrapped_canada_secondary(self):
        job = {
            "location": "New York, NY (HQ)",
            "secondaryLocations": [{"location": "Remote (Canada)"}],
        }
        self.assertEqual(_location(job), "Canada (also New York, NY (HQ))")

    def test_primary_canada_unchanged_when_no_useful_secondary(self):
        job = {
            "location": "Canada",
            "secondaryLocations": [{"location": "United Kingdom"}],
        }
        self.assertEqual(_location(job), "Canada")

    def test_us_only_without_canada_secondary_stays_us(self):
        job = {
            "location": "United States",
            "secondaryLocations": [{"location": "United Kingdom"}],
        }
        self.assertEqual(_location(job), "United States")
        self.assertTrue(_location_suggests_usa(_location(job)))

    def test_string_secondary_locations(self):
        job = {
            "location": "United States",
            "secondaryLocations": ["Canada", "United Kingdom"],
        }
        self.assertEqual(_location(job), "Canada (also United States)")

    def test_annotate_preserves_remote_on_secondary_canada_label(self):
        base = _location(clickhouse_cloud_infra())
        annotated = _annotate_location_arrangement(clickhouse_cloud_infra(), base)
        self.assertEqual(annotated, "Toronto, ON (also United States) (Remote)")

    def test_annotate_preserves_hybrid(self):
        item = {
            "workplaceType": "Hybrid",
            "isRemote": True,
            "location": "United States",
            "secondaryLocations": [
                {
                    "location": "Canada",
                    "address": {
                        "postalAddress": {
                            "addressLocality": "Toronto",
                            "addressRegion": "Ontario",
                            "addressCountry": "Canada",
                        }
                    },
                }
            ],
        }
        base = _location(item)
        self.assertEqual(
            _annotate_location_arrangement(item, base),
            "Toronto, ON (also United States) (Hybrid)",
        )

    def test_eligibility_passes_for_secondary_canada_remote(self):
        loc = _annotate_location_arrangement(
            clickhouse_cloud_infra(), _location(clickhouse_cloud_infra())
        )
        elig, verdict, reasons, _ = classify_canada_eligibility(
            {
                "title": "Senior Software Engineer - Cloud Infrastructure",
                "location_raw": loc,
                "description": "Build cloud infrastructure.",
            },
            PUBLIC_SEARCH,
        )
        self.assertEqual(elig, "ELIGIBLE")
        self.assertEqual(verdict, "PASS")
        self.assertFalse(
            any("us-only" in r.casefold() or "non-canadian" in r.casefold() for r in reasons)
        )

    def test_fetch_surfaces_secondary_canada(self):
        payload = {"jobs": [clickhouse_cloud_infra()]}
        result = AshbyAdapter(client=_client(payload)).fetch_company(
            {"name": "ClickHouse", "board_token": "clickhouse"}
        )
        self.assertEqual(len(result.jobs), 1)
        loc = result.jobs[0].location_raw or ""
        self.assertIn("Toronto, ON", loc)
        self.assertIn("United States", loc)
        self.assertIn("Remote", loc)


if __name__ == "__main__":
    unittest.main()
