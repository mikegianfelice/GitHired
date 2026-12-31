"""Remote North America / NAMER eligibility (approved 2026-12-31)."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

from jobseek.filters.location import classify_canada_eligibility, is_north_america_remote
from jobseek.public_shortlist.export import (
    PUBLIC_SEARCH,
    _remote_scope,
    public_location_label,
    select_public_jobs,
)


class NamerRemoteEligibilityTests(unittest.TestCase):
    def test_is_north_america_remote_tokens(self):
        self.assertTrue(is_north_america_remote("NAMER (Remote)"))
        self.assertTrue(is_north_america_remote("North America (Remote)"))
        self.assertTrue(is_north_america_remote("Remote - North America"))
        self.assertFalse(is_north_america_remote("Americas (Remote)"))
        self.assertFalse(is_north_america_remote("NAMER (On-site)"))
        self.assertFalse(is_north_america_remote("NAMER (Hybrid)"))
        self.assertFalse(is_north_america_remote("NAMER"))

    def test_namer_remote_eligible(self):
        elig, verdict, reasons, _ = classify_canada_eligibility(
            {
                "title": "Senior Software Engineer",
                "location_raw": "NAMER (Remote)",
                "description": "Remote across North America.",
            },
            PUBLIC_SEARCH,
        )
        self.assertEqual(elig, "ELIGIBLE")
        self.assertEqual(verdict, "PASS")
        self.assertTrue(any("north america" in r.casefold() or "namer" in r.casefold() for r in reasons))

    def test_north_america_remote_eligible(self):
        elig, verdict, _, _ = classify_canada_eligibility(
            {
                "title": "Software Engineer",
                "location_raw": "North America (Remote)",
                "description": "",
            },
            PUBLIC_SEARCH,
        )
        self.assertEqual(elig, "ELIGIBLE")
        self.assertEqual(verdict, "PASS")

    def test_remote_dash_north_america_eligible(self):
        elig, verdict, _, _ = classify_canada_eligibility(
            {
                "title": "Backend Engineer",
                "location_raw": "Remote - North America",
                "description": "",
            },
            PUBLIC_SEARCH,
        )
        self.assertEqual(elig, "ELIGIBLE")
        self.assertEqual(verdict, "PASS")

    def test_americas_remote_unchanged_uncertain(self):
        elig, verdict, _, _ = classify_canada_eligibility(
            {
                "title": "Software Engineer",
                "location_raw": "Americas (Remote)",
                "description": "",
            },
            PUBLIC_SEARCH,
        )
        self.assertEqual(elig, "UNCERTAIN")
        self.assertEqual(verdict, "FLAG")

    def test_americas_remote_canada_hire_in_description_eligible(self):
        elig, verdict, _, _ = classify_canada_eligibility(
            {
                "title": "Software Engineer",
                "location_raw": "Americas (Remote)",
                "description": "We hire from Canada for this role.",
            },
            PUBLIC_SEARCH,
        )
        self.assertEqual(elig, "ELIGIBLE")
        self.assertEqual(verdict, "PASS")

    def test_namer_onsite_not_eligible(self):
        elig, verdict, _, _ = classify_canada_eligibility(
            {
                "title": "Software Engineer",
                "location_raw": "NAMER (On-site)",
                "description": "Office role.",
            },
            PUBLIC_SEARCH,
        )
        self.assertEqual(elig, "UNCERTAIN")
        self.assertEqual(verdict, "FLAG")

    def test_namer_hybrid_not_eligible(self):
        elig, verdict, _, _ = classify_canada_eligibility(
            {
                "title": "Software Engineer",
                "location_raw": "NAMER (Hybrid)",
                "description": "Hybrid North America hubs.",
            },
            PUBLIC_SEARCH,
        )
        self.assertEqual(elig, "UNCERTAIN")
        self.assertEqual(verdict, "FLAG")

    def test_public_label_is_north_america_remote_not_canada_wide(self):
        self.assertEqual(
            public_location_label("NAMER (Remote)"),
            "North America (Remote)",
        )
        self.assertEqual(
            public_location_label("Remote - North America"),
            "North America (Remote)",
        )
        self.assertNotIn("Canada", public_location_label("NAMER (Remote)"))

    def test_remote_scope_americas_not_canada(self):
        label = public_location_label("NAMER (Remote)")
        scope = _remote_scope(label, "remote", [])
        self.assertEqual(scope, "americas")
        self.assertNotEqual(scope, "canada")

    def test_select_public_jobs_publishes_namer_remote(self):
        now = datetime(2026, 12, 31, tzinfo=timezone.utc)
        jobs = [
            {
                "title": "Senior Software Engineer",
                "company": "Shopify",
                "location_raw": "NAMER (Remote)",
                "description": "Build commerce. Python Ruby.",
                "description_complete": 1,
                "apply_url": "https://www.shopify.com/careers/senior-software-engineer_abc123",
                "url": "https://www.shopify.com/careers/senior-software-engineer_abc123",
                "last_seen": now.isoformat(),
                "first_seen": now.isoformat(),
                "posted_date": "2026-12-20",
                "source": "rss",
                "removed_at": None,
            }
        ]
        out = select_public_jobs(jobs, now=now, search_cfg=PUBLIC_SEARCH, require_complete=True)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].location, "North America (Remote)")
        self.assertEqual(out[0].remote_scope, "americas")
        self.assertIsNone(out[0].province)
        self.assertEqual(out[0].work_arrangement, "remote")


if __name__ == "__main__":
    unittest.main()
