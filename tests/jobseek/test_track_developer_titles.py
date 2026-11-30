"""Regression: shared Developer / specialist titles + non-IC exclusions.

Policy note: ``Developer Relations Engineer`` is EXCLUDED (devrel / advocacy,
not an IC software role). Same for Developer Advocate and Product Developer.
"""

from __future__ import annotations

import unittest

from jobseek.filters.tracks import (
    DEFAULT_TRACK_ALIASES,
    match_track,
    public_track_aliases,
    title_matches_selected_tracks,
)
from jobseek.public_shortlist.export import PUBLIC_SEARCH
from jobseek.showcase.top_paying import SHOWCASE_SEARCH


PUBLIC_CFG = {
    "tracks": list(DEFAULT_TRACK_ALIASES.keys()),
    "track_aliases": public_track_aliases(),
}


class SharedDeveloperTitleTests(unittest.TestCase):
    def test_showcase_and_public_use_shared_aliases(self):
        shared = public_track_aliases()
        self.assertEqual(SHOWCASE_SEARCH["track_aliases"], shared)
        self.assertEqual(PUBLIC_SEARCH["track_aliases"], shared)
        self.assertIn("Developer", shared["software_engineering"])
        self.assertIn("AI Developer", shared["ai_engineering"])

    def test_positive_titles_match(self):
        titles = [
            "AI Developer Specialist – Commercial and Global Specialty Lines",
            "Senior AI Developer",
            "Senior Full stack AI Developer",
            "Senior Java Developer",
            "Senior Android Developer",
            "Android Programmer Analyst",
            "Bilingual LLM Generative AI Developer",
            "Full Stack Developer",
            "Backend Developer",
            "Python Developer",
            "SDET",
            "Research Engineer",
            "Applied Scientist",
            "AI Specialist",
            "Application Developer",
            ".NET Developer",
        ]
        for title in titles:
            with self.subTest(title=title):
                self.assertTrue(
                    title_matches_selected_tracks(title, PUBLIC_CFG),
                    msg=f"expected match for {title!r}",
                )
                self.assertTrue(
                    title_matches_selected_tracks(title, SHOWCASE_SEARCH),
                    msg=f"showcase miss for {title!r}",
                )

    def test_exclusions(self):
        excluded = [
            "Developer Advocate",
            "Developer Relations Engineer",  # policy: EXCLUDED (devrel)
            "Developer Marketing Manager",
            "Developer Engagement Lead",
            "Developer Success Manager",
            "Community Manager",
            "Product Developer",  # Arc'teryx-style non-software
            "Business Development Representative",
            "Business Developer",
            "Real Estate Developer",
            "Land Developer",
            "Design Developer",
            "Sales Development Representative",
        ]
        for title in excluded:
            with self.subTest(title=title):
                m = match_track(title, PUBLIC_CFG)
                self.assertFalse(m.matched, msg=f"should exclude {title!r}: {m.reasons}")


if __name__ == "__main__":
    unittest.main()
