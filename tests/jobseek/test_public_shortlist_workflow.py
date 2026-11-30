"""Regression guards for the public-shortlist GitHub Actions workflow."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "public-shortlist-pages.yml"


class PublicShortlistWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def test_workflow_file_exists(self) -> None:
        self.assertTrue(WORKFLOW.is_file())

    def test_restores_and_saves_jobseek_state_cache(self) -> None:
        self.assertIn("actions/cache/restore@", self.text)
        self.assertIn("actions/cache/save@", self.text)
        self.assertIn("jobseek-state-public-shortlist-", self.text)
        self.assertIn("validate_jobseek_state.py validate", self.text)
        self.assertIn("validate_jobseek_state.py prepare", self.text)
        # Save even when discover/enrich/export fail.
        self.assertIn("if: always()", self.text)
        restore_idx = self.text.index("Restore jobseek state cache")
        validate_idx = self.text.index("Validate restored jobseek state")
        discover_idx = self.text.index("Discover (list-only)")
        prepare_idx = self.text.index("Prepare jobseek state for cache")
        save_idx = self.text.index("Save jobseek state cache")
        self.assertLess(restore_idx, validate_idx)
        self.assertLess(validate_idx, discover_idx)
        self.assertLess(discover_idx, prepare_idx)
        self.assertLess(prepare_idx, save_idx)

    def test_does_not_upload_db_to_pages(self) -> None:
        # Pages artifact path must stay `site`, never data/.
        self.assertIn("path: site", self.text)
        self.assertNotIn("path: data", self.text)

    def test_schedule_and_concurrency_unchanged(self) -> None:
        self.assertIn('cron: "17 11 * * *"', self.text)
        self.assertIn("group: public-shortlist-pages", self.text)
        self.assertIn("cancel-in-progress: false", self.text)

    def test_static_preserve_not_in_this_workflow(self) -> None:
        # site-pages-static.yml owns preserve; shortlist must not regress into it.
        self.assertNotIn("site-pages-static", self.text)


if __name__ == "__main__":
    unittest.main()
