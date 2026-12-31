"""Regression: 2026-12-31 coverage employers + ATS resolutions."""

from __future__ import annotations

import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPANIES = ROOT / "config" / "companies.yaml"

NEW_EMPLOYERS = {
    "2K": ("greenhouse", "2k"),
    "Carta": ("greenhouse", "carta"),
    "Kabam": ("lever", "kabam"),
    "Pinterest": ("greenhouse", "pinterest"),
    "Xero": ("ashby", "xero"),
    "Hootsuite SmartRecruiters": ("smartrecruiters", "Hootsuite"),
}

RESOLVED_UNKNOWN = {
    "Dialogue": ("rippling", "dialogue-en"),
    "Dapper Labs": ("ashby", "dapper"),
    "Interac": ("workday", "interac.wd3.myworkdayjobs.com/interac/Interac"),
    "Plooto": ("lever", "plooto"),
    "Procurify": ("ashby", "procurify"),
}

WORKDAY = {
    "Unity": {
        "host": "unitytech.wd1.myworkdayjobs.com",
        "tenant": "unitytech",
        "site": "Unity",
    },
    "Points": {
        "host": "plusgrade.wd10.myworkdayjobs.com",
        "tenant": "plusgrade",
        "site": "Plusgrade_External_Site",
    },
    "ApplyBoard": {
        "host": "applyboard.wd3.myworkdayjobs.com",
        "tenant": "applyboard",
        "site": "ApplyBoardNH",
    },
}


class CompaniesCoverage20261231Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = yaml.safe_load(COMPANIES.read_text())
        cls.companies = data["companies"]
        cls.by_name = {c["name"]: c for c in cls.companies}

    def test_no_duplicate_ats_tokens(self):
        keys = [
            (
                str(c.get("ats") or "").casefold(),
                str(c.get("board_token") or "").casefold().strip(),
            )
            for c in self.companies
            if c.get("board_token")
        ]
        self.assertEqual(len(keys), len(set(keys)))

    def test_new_employers_enabled(self):
        for name, (ats, token) in NEW_EMPLOYERS.items():
            with self.subTest(name=name):
                c = self.by_name[name]
                self.assertTrue(c.get("enabled"))
                self.assertEqual(c.get("ats"), ats)
                self.assertEqual(c.get("board_token"), token)

    def test_resolved_unknown_ats(self):
        for name, (ats, token) in RESOLVED_UNKNOWN.items():
            with self.subTest(name=name):
                c = self.by_name[name]
                self.assertTrue(c.get("enabled"))
                self.assertEqual(c.get("ats"), ats)
                self.assertEqual(c.get("board_token"), token)

    def test_workday_employers(self):
        for name, meta in WORKDAY.items():
            with self.subTest(name=name):
                c = self.by_name[name]
                self.assertTrue(c.get("enabled"))
                self.assertEqual(c.get("ats"), "workday")
                self.assertEqual(c.get("workday_host"), meta["host"])
                self.assertEqual(c.get("workday_tenant"), meta["tenant"])
                self.assertEqual(c.get("workday_site"), meta["site"])
                self.assertIn(meta["site"], c.get("board_token") or "")

    def test_unconfirmed_unknowns_left_alone(self):
        for name in ("Bench", "Clio", "FreshBooks"):
            c = self.by_name[name]
            ats = (c.get("ats") or "unknown").strip().lower()
            self.assertIn(ats, {"", "unknown"})
            self.assertFalse(c.get("board_token"))


if __name__ == "__main__":
    unittest.main()
