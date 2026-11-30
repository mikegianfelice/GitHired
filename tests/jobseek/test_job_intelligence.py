"""Deterministic job intelligence extract."""

from __future__ import annotations

import unittest

from jobseek.intelligence.extract import content_hash, extract_job_intelligence


class JobIntelligenceTests(unittest.TestCase):
    def test_does_not_require_mentioned_only_tech(self):
        intel = extract_job_intelligence(
            {
                "title": "Senior Software Engineer II, Applied AI",
                "description": "Build applied AI features with Python and RAG for customers.",
                "technologies": ["Python", "RAG", "LangChain", "AWS"],
                "track": "software_engineering",
            }
        )
        self.assertEqual(intel["role_subfamily"], "applied_ai")
        self.assertEqual(intel["engineering_vs_research"], "engineering")
        self.assertTrue(intel["customer_facing"])
        self.assertEqual(intel["required_technologies"], [])
        self.assertIn("Python", intel["optional_technologies"] + intel["mentioned_technologies"])
        self.assertTrue(intel["untrusted_source"])

    def test_required_cue_detected(self):
        intel = extract_job_intelligence(
            {
                "title": "Data Engineer",
                "description": "Requirements: must have Python and SQL experience. Nice to have Spark.",
                "technologies": ["Python", "SQL", "Spark"],
            }
        )
        self.assertIn("Python", intel["required_technologies"])
        self.assertTrue(
            "Spark" in intel["preferred_technologies"] or "Spark" in intel["optional_technologies"]
        )

    def test_content_hash_stable(self):
        a = content_hash(title="A", description="B", technologies=["Python"])
        b = content_hash(title="A", description="B", technologies=["Python"])
        c = content_hash(title="A", description="C", technologies=["Python"])
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


if __name__ == "__main__":
    unittest.main()
