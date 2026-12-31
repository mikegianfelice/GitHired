"""Ensure shared skill vocabulary stays wired across Python and the static site."""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VOCAB = ROOT / "jobseek" / "data" / "skill_vocabulary.json"
SITE_JS = ROOT / "site" / "skill-vocabulary.js"
API_ALIASES = ROOT / "api" / "data" / "skill_aliases.json"
INDEX = ROOT / "site" / "index.html"
GENERATOR = ROOT / "tools" / "generate_skill_vocab_site.py"


class SkillVocabularySyncTests(unittest.TestCase):
    def test_vocab_file_exists_and_has_skills(self):
        doc = json.loads(VOCAB.read_text(encoding="utf-8"))
        skills = doc["skills"]
        self.assertGreaterEqual(len(skills), 100)
        labels = {s["canonical"] for s in skills}
        for required in (
            "C++",
            "C#",
            ".NET",
            "Observability",
            "AI Agents",
            "Vue.js",
            "DynamoDB",
            "OpenTelemetry",
            "Machine Learning",
            "LLM",
        ):
            self.assertIn(required, labels)
        practice = [s for s in skills if s.get("category") == "practice"]
        self.assertGreaterEqual(len(practice), 10)

    def test_python_extractor_loads_all_labels(self):
        from jobseek.skills.tech_extract import known_skill_labels, vocabulary_path

        self.assertEqual(vocabulary_path().resolve(), VOCAB.resolve())
        self.assertEqual(
            known_skill_labels(),
            [s["canonical"] for s in json.loads(VOCAB.read_text())["skills"]],
        )

    def test_generated_site_js_is_current(self):
        before_site = SITE_JS.read_text(encoding="utf-8")
        before_api = API_ALIASES.read_text(encoding="utf-8") if API_ALIASES.exists() else ""
        subprocess.run(
            ["python3", str(GENERATOR)],
            cwd=str(ROOT),
            check=True,
            capture_output=True,
            text=True,
        )
        after_site = SITE_JS.read_text(encoding="utf-8")
        after_api = API_ALIASES.read_text(encoding="utf-8")
        self.assertEqual(
            before_site,
            after_site,
            "site/skill-vocabulary.js is stale — run tools/generate_skill_vocab_site.py",
        )
        self.assertEqual(
            before_api,
            after_api,
            "api/data/skill_aliases.json is stale — run tools/generate_skill_vocab_site.py",
        )
        self.assertIn('"ml": "machine learning"', after_api)
        self.assertIn('"llms": "llm"', after_api)
        self.assertIn('"js": "javascript"', after_api)

    def test_index_loads_skill_vocabulary_before_match_engine(self):
        html = INDEX.read_text(encoding="utf-8")
        vocab_at = html.find("skill-vocabulary.js")
        match_at = html.find("match-engine.js")
        self.assertGreaterEqual(vocab_at, 0)
        self.assertGreaterEqual(match_at, 0)
        self.assertLess(vocab_at, match_at)


if __name__ == "__main__":
    unittest.main()
