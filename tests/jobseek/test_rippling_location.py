"""Rippling list-time location formatting (no invented CAD/geo)."""

from __future__ import annotations

import unittest

from jobseek.adapters.rippling import _location


class RipplingLocationTests(unittest.TestCase):
    def test_remote_canada_list_row(self):
        # Recorded Nesto-style list location (2026-11-30).
        job = {
            "locations": [
                {
                    "name": "Canada",
                    "country": "Canada",
                    "countryCode": "CA",
                    "state": None,
                    "city": None,
                    "workplaceType": "REMOTE",
                }
            ]
        }
        loc = _location(job)
        self.assertIsNotNone(loc)
        assert loc is not None
        self.assertIn("Canada", loc)
        self.assertIn("Remote", loc)

    def test_onsite_city_row(self):
        job = {
            "locations": [
                {
                    "name": "New York, NY",
                    "country": "United States",
                    "countryCode": "US",
                    "state": "New York",
                    "city": "New York",
                    "workplaceType": "ON_SITE",
                }
            ]
        }
        loc = _location(job)
        self.assertIsNotNone(loc)
        assert loc is not None
        self.assertTrue("New York" in loc or "United States" in loc)

    def test_missing_location_none(self):
        self.assertIsNone(_location({"name": "Engineer"}))


if __name__ == "__main__":
    unittest.main()
