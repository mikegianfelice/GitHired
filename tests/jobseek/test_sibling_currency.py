"""Evidence-only sibling CAD/USD reconciliation (Hopper AI Trust case)."""

from __future__ import annotations

import unittest

from jobseek.compensation.sibling_currency import (
    english_title_stem,
    reconcile_sibling_currency,
)


class SiblingCurrencyTests(unittest.TestCase):
    def test_english_stem_from_bilingual_title(self):
        stem = english_title_stem(
            "Ingénieur(e) IA en déploiement avancé// Forward Deployed Engineer, AI Trust and Reliability"
        )
        self.assertEqual(stem, "forward deployed engineer, ai trust and reliability")

    def test_relabels_usd_when_cad_sibling_evidenced(self):
        jobs = [
            {
                "id": "usd",
                "company": "Hopper",
                "title": "Forward Deployed Engineer, AI Trust and Reliability",
                "location": "Canada - Remote",
                "province": None,
                "remote_scope": "canada",
                "salary_min": 250000,
                "salary_max": 320000,
                "salary_currency": "USD",
                "salary_max_cad": 432000,
            },
            {
                "id": "cad",
                "company": "Hopper",
                "title": "Ingénieur(e) IA// Forward Deployed Engineer, AI Trust and Reliability",
                "location": "Montréal - Remote",
                "province": "QC",
                "remote_scope": "province",
                "salary_min": 250000,
                "salary_max": 320000,
                "salary_currency": "CAD",
                "salary_max_cad": 320000,
            },
        ]
        out = reconcile_sibling_currency(jobs)
        usd = next(j for j in out if j["id"] == "usd")
        cad = next(j for j in out if j["id"] == "cad")
        self.assertEqual(usd["salary_currency"], "CAD")
        self.assertEqual(usd["salary_max_cad"], 320000)
        self.assertIn("sibling", (usd.get("compensation_note") or "").lower())
        self.assertEqual(cad["salary_currency"], "CAD")

    def test_does_not_invent_cad_without_sibling(self):
        jobs = [
            {
                "id": "usd",
                "company": "Hopper",
                "title": "Forward Deployed Engineer, AI Trust and Reliability",
                "location": "Canada - Remote",
                "remote_scope": "canada",
                "salary_min": 250000,
                "salary_max": 320000,
                "salary_currency": "USD",
            }
        ]
        out = reconcile_sibling_currency(jobs)
        self.assertEqual(out[0]["salary_currency"], "USD")

    def test_does_not_relabel_different_bands(self):
        jobs = [
            {
                "id": "usd",
                "company": "Hopper",
                "title": "Forward Deployed Engineer, AI Trust and Reliability",
                "location": "Canada - Remote",
                "remote_scope": "canada",
                "salary_min": 250000,
                "salary_max": 320000,
                "salary_currency": "USD",
            },
            {
                "id": "cad",
                "company": "Hopper",
                "title": "Forward Deployed Engineer, AI Trust and Reliability",
                "location": "Montréal - Remote",
                "province": "QC",
                "remote_scope": "province",
                "salary_min": 200000,
                "salary_max": 250000,
                "salary_currency": "CAD",
            },
        ]
        out = reconcile_sibling_currency(jobs)
        self.assertEqual(next(j for j in out if j["id"] == "usd")["salary_currency"], "USD")

    def test_travel_intelligence_is_not_sibling_of_ai_trust(self):
        """Different English stems must not cross-reconcile (Hopper Travel vs AI Trust)."""
        jobs = [
            {
                "id": "ai_trust_usd",
                "company": "Hopper",
                "title": "Forward Deployed Engineer, AI Trust and Reliability",
                "location": "Canada - Remote",
                "remote_scope": "canada",
                "salary_min": 250000,
                "salary_max": 320000,
                "salary_currency": "USD",
            },
            {
                "id": "travel_cad",
                "company": "Hopper",
                "title": "Forward Deployed AI Engineer, Travel Intelligence",
                "location": "Canada - Remote",
                "remote_scope": "canada",
                "salary_min": 250000,
                "salary_max": 320000,
                "salary_currency": "CAD",
            },
            {
                "id": "travel_fr_cad",
                "company": "Hopper",
                "title": (
                    "Ingénieur(e) IA en déploiement avancé, Travel Intelligence// "
                    "Forward Deployed AI Engineer, Travel Intelligence"
                ),
                "location": "Montréal - Remote",
                "province": "QC",
                "remote_scope": "province",
                "salary_min": 250000,
                "salary_max": 320000,
                "salary_currency": "CAD",
            },
        ]
        out = reconcile_sibling_currency(jobs)
        self.assertEqual(
            next(j for j in out if j["id"] == "ai_trust_usd")["salary_currency"],
            "USD",
        )


if __name__ == "__main__":
    unittest.main()
