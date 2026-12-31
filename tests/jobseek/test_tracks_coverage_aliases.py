"""Coverage-audit title aliases: security/QA/SDE/French + bare Engineer gating."""

from __future__ import annotations

import unittest

from jobseek.filters.tracks import (
    DEFAULT_TRACK_ALIASES,
    is_bare_engineer_title,
    match_track,
    normalize_role_title,
    title_matches_selected_tracks,
)


SOFTWARE = {
    "tracks": ["software_engineering"],
    "track_aliases": {
        "software_engineering": DEFAULT_TRACK_ALIASES["software_engineering"],
    },
}

ALL_TRACKS = {
    "tracks": list(DEFAULT_TRACK_ALIASES.keys()),
    "track_aliases": {
        track: list(phrases) for track, phrases in DEFAULT_TRACK_ALIASES.items()
    },
}


class NormalizeRoleTitleTests(unittest.TestCase):
    def test_french_gender_and_accents(self):
        self.assertEqual(
            normalize_role_title("Développeur(euse) Fullstack Sr."),
            "developpeur fullstack sr.",
        )
        self.assertEqual(
            normalize_role_title("Développeuse logiciel"),
            "developpeur logiciel",
        )
        self.assertEqual(
            normalize_role_title("Ingénieur(e) logiciel"),
            "ingenieur logiciel",
        )
        self.assertIn(
            "fiabilite",
            normalize_role_title("Ingénieur sénior en fiabilité des sites"),
        )


class CoverageAliasTests(unittest.TestCase):
    def test_security_and_devsecops(self):
        for title, track in [
            ("Security Engineer", "software_engineering"),
            ("Application Security Engineer", "software_engineering"),
            ("Cloud Security Engineer", "software_engineering"),
            ("Product Security Engineer", "software_engineering"),
            ("DevSecOps Engineer", "devops_sre"),
        ]:
            with self.subTest(title=title):
                result = match_track(title, ALL_TRACKS)
                self.assertTrue(result.matched, result.reasons)
                self.assertIn(track, result.tracks)

    def test_product_qa_sde_mobile_game_embedded(self):
        titles = [
            "Product Engineer",
            "QA Engineer",
            "Senior QA Engineer",
            "Quality Assurance Engineer",
            "Software Development Engineer",
            "Software Dev Engineer",
            "SDET",
            "Android Engineer",
            "iOS Engineer",
            "Front End Engineer",
            "Frontend Engineer",
            "Gameplay Programmer",
            "Engine Programmer",
            "Tools Programmer",
            "Graphics Programmer",
            "Online Programmer",
            "AI Programmer",
            "Firmware Engineer",
            "Embedded Software Engineer",
        ]
        for title in titles:
            with self.subTest(title=title):
                self.assertTrue(
                    title_matches_selected_tracks(title, SOFTWARE),
                    msg=f"expected software match for {title!r}",
                )

    def test_no_bare_engineer_alias(self):
        aliases = DEFAULT_TRACK_ALIASES["software_engineering"]
        self.assertNotIn("Engineer", aliases)
        self.assertFalse(title_matches_selected_tracks("Engineer", SOFTWARE))
        self.assertFalse(title_matches_selected_tracks("Senior Engineer", SOFTWARE))

    def test_bare_engineer_requires_software_department(self):
        self.assertTrue(is_bare_engineer_title("Engineer"))
        self.assertTrue(is_bare_engineer_title("Senior Engineer"))
        self.assertTrue(is_bare_engineer_title("Engineer - Accounting Core"))
        self.assertTrue(is_bare_engineer_title("Lead Engineer - Xeroforce"))
        self.assertFalse(is_bare_engineer_title("Software Engineer"))
        self.assertFalse(is_bare_engineer_title("Data Engineer"))
        self.assertTrue(
            title_matches_selected_tracks(
                "Engineer", SOFTWARE, department="Engineering"
            )
        )
        self.assertTrue(
            title_matches_selected_tracks(
                "Senior Engineer",
                SOFTWARE,
                department="Product & Technology",
            )
        )
        self.assertTrue(
            title_matches_selected_tracks(
                "Engineer - Accounting Core",
                SOFTWARE,
                department="Engineering",
            )
        )
        self.assertFalse(
            title_matches_selected_tracks(
                "Engineer", SOFTWARE, department="Mechanical Engineering"
            )
        )
        self.assertFalse(
            title_matches_selected_tracks(
                "Senior Engineer", SOFTWARE, department="Field Service"
            )
        )
        self.assertFalse(
            title_matches_selected_tracks("Mechanical Engineer", SOFTWARE)
        )
        self.assertFalse(
            title_matches_selected_tracks("Sales Engineer", SOFTWARE)
        )

    def test_existing_exclusions_unchanged(self):
        self.assertFalse(
            title_matches_selected_tracks("Senior Data Scientist", SOFTWARE)
        )
        self.assertFalse(
            title_matches_selected_tracks("Sales Engineer", ALL_TRACKS)
        )
        intern = match_track("Software Engineer Intern", SOFTWARE)
        # Title still matches track alias; seniority gate is separate.
        self.assertTrue(intern.matched)

    def test_french_titles(self):
        cases = [
            ("Développeur(euse) Fullstack Sr.", "software_engineering"),
            ("Développeur logiciel", "software_engineering"),
            ("Développeuse back-end", "software_engineering"),
            ("Ingénieur logiciel", "software_engineering"),
            ("Ingénieur sénior en fiabilité des sites", "devops_sre"),
            ("Ingénieur DevOps", "devops_sre"),
            ("Ingénieur de données", "data_engineering"),
            ("Ingénieur en apprentissage automatique", "ml_engineering"),
            ("Architecte logiciel", "software_engineering"),
            ("Architecte infonuagique", "cloud_engineering"),
            ("Analyste programmeur", "software_engineering"),
        ]
        for title, track in cases:
            with self.subTest(title=title):
                result = match_track(title, ALL_TRACKS)
                self.assertTrue(result.matched, result.reasons)
                self.assertIn(track, result.tracks)


if __name__ == "__main__":
    unittest.main()
