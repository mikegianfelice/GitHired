"""YAML seed must promote unknown-ATS disabled rows when adapters land."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jobseek.db.store import Database


class SeedCompaniesEnablePromotionTests(unittest.TestCase):
    def test_unknown_disabled_promotes_when_yaml_enables_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            try:
                db.seed_companies_from_yaml(
                    [
                        {
                            "name": "OpenText",
                            "careers_url": "https://careers.opentext.com/us/en",
                            "ats": "unknown",
                            "enabled": False,
                            "notes": "old placeholder",
                        },
                        {
                            "name": "Rogers",
                            "careers_url": "https://jobs.rogers.com/",
                            "ats": "unknown",
                            "enabled": False,
                        },
                    ]
                )
                rows = {r["name"]: r for r in db.list_companies()}
                self.assertFalse(rows["OpenText"]["enabled"])
                self.assertEqual(rows["OpenText"]["ats"], "unknown")
                self.assertFalse(rows["Rogers"]["enabled"])

                db.seed_companies_from_yaml(
                    [
                        {
                            "name": "OpenText",
                            "careers_url": "https://careers.opentext.com/us/en",
                            "ats": "phenom",
                            "board_token": "https://careers.opentext.com/us/en/sitemap.xml",
                            "enabled": True,
                            "sitemap_url": "https://careers.opentext.com/us/en/sitemap.xml",
                        },
                        {
                            "name": "Rogers",
                            "careers_url": "https://jobs.rogers.com/",
                            "ats": "successfactors_rss",
                            "board_token": "https://jobs.rogers.com/sitemap.xml",
                            "enabled": True,
                            "sitemap_url": "https://jobs.rogers.com/sitemap.xml",
                        },
                    ]
                )
                rows = {r["name"]: r for r in db.list_companies()}
                self.assertTrue(rows["OpenText"]["enabled"])
                self.assertEqual(rows["OpenText"]["ats"], "phenom")
                self.assertTrue(rows["Rogers"]["enabled"])
                self.assertEqual(rows["Rogers"]["ats"], "successfactors_rss")
            finally:
                db.close()

    def test_deliberate_disable_with_known_ats_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            try:
                db.upsert_company(
                    name="Oracle",
                    careers_url="https://example.com/careers",
                    ats="unknown",
                    enabled=False,
                    source="yaml",
                )
                # Still unknown in YAML and disabled — stay disabled.
                db.seed_companies_from_yaml(
                    [
                        {
                            "name": "Oracle",
                            "careers_url": "https://example.com/careers",
                            "ats": "unknown",
                            "enabled": False,
                        }
                    ]
                )
                self.assertFalse(db.list_companies()[0]["enabled"])

                # Known ATS deliberately disabled in DB while YAML enables → keep off.
                db.upsert_company(
                    name="StayOff",
                    careers_url="https://boards.greenhouse.io/stayoff",
                    ats="greenhouse",
                    board_token="stayoff",
                    enabled=False,
                    source="manual",
                )
                db.seed_companies_from_yaml(
                    [
                        {
                            "name": "StayOff",
                            "careers_url": "https://boards.greenhouse.io/stayoff",
                            "ats": "greenhouse",
                            "board_token": "stayoff",
                            "enabled": True,
                        }
                    ]
                )
                row = next(r for r in db.list_companies() if r["name"] == "StayOff")
                self.assertFalse(row["enabled"])
                self.assertEqual(row["ats"], "greenhouse")
            finally:
                db.close()

    def test_excluded_row_not_enabled_by_yaml(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            try:
                db.upsert_company(
                    name="BlockedCo",
                    careers_url="https://example.com",
                    ats="unknown",
                    enabled=False,
                    excluded=True,
                    validation_status="excluded",
                )
                db.seed_companies_from_yaml(
                    [
                        {
                            "name": "BlockedCo",
                            "careers_url": "https://example.com",
                            "ats": "phenom",
                            "enabled": True,
                        }
                    ]
                )
                row = db.list_companies()[0]
                self.assertFalse(row["enabled"])
                self.assertTrue(row["excluded"])
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
