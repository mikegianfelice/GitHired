"""Tests for README top-paying showcase selection and refresh."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from jobseek.showcase.readme import (
    END_MARKER,
    START_MARKER,
    render_apply_links_line,
    render_section,
    replace_section,
    update_readme_file,
)
from jobseek.showcase.refresh import refresh_readme
from jobseek.showcase.svg_dashboard import render_dashboard_svg
from jobseek.showcase.top_paying import (
    ShowcaseJob,
    annualize_for_rank,
    discovery_date_label,
    format_salary_range,
    is_career_page_verified,
    is_job_specific_apply_url,
    is_valid_apply_url,
    select_top_paying_jobs,
    verified_date_label,
)


def _job(**kwargs):
    base = {
        "title": "Senior Software Engineer",
        "company": "Acme",
        "salary_min": 150000,
        "salary_max": 180000,
        "salary_currency": "CAD",
        "location_raw": "Remote, Canada",
        "apply_url": "https://boards.greenhouse.io/acme/jobs/1",
        "url": "https://boards.greenhouse.io/acme/jobs/1",
        "last_seen": "2026-10-28T12:00:00Z",
        "first_seen": "2026-10-28T12:00:00Z",
        "source": "greenhouse",
        "removed_at": None,
    }
    base.update(kwargs)
    return base


def _showcase(**kwargs) -> ShowcaseJob:
    base = dict(
        title="Senior Software Engineer",
        company="Acme",
        salary_min=150000.0,
        salary_max=180000.0,
        salary_currency="CAD",
        location_raw="Remote, Canada",
        eligibility_label="Remote, Canada",
        apply_url="https://boards.greenhouse.io/acme/jobs/1",
        verified_at="2026-10-28",
        source="greenhouse",
        rank_cad=180000.0,
        career_page_verified=True,
        discovered_today=False,
        first_seen="2026-10-28",
        location_tag="Remote, Canada",
        work_mode_tag="Remote",
    )
    base.update(kwargs)
    return ShowcaseJob(**base)


NOW = datetime(2026, 10, 29, 15, 0, tzinfo=timezone.utc)


class TestSalaryNormalization(unittest.TestCase):
    def test_cad_annual_high(self):
        self.assertEqual(
            annualize_for_rank(salary_min=100_000, salary_max=150_000, currency="CAD"),
            150_000,
        )

    def test_usd_converted_with_documented_fx(self):
        self.assertAlmostEqual(
            annualize_for_rank(
                salary_min=100_000, salary_max=100_000, currency="USD", fx_usd_cad=1.35
            ),
            135_000,
        )

    def test_rejects_hourly_noise(self):
        self.assertIsNone(annualize_for_rank(salary_min=45, salary_max=55, currency="CAD"))

    def test_rejects_unknown_currency(self):
        self.assertIsNone(
            annualize_for_rank(salary_min=100_000, salary_max=120_000, currency="EUR")
        )

    def test_format_range(self):
        self.assertEqual(format_salary_range(140_000, 180_000, "CAD"), "CAD 140,000–180,000")
        self.assertEqual(format_salary_range(200_000, 200_000, "USD"), "USD 200,000")


class TestLinkValidation(unittest.TestCase):
    def test_accepts_direct_ats(self):
        self.assertTrue(
            is_valid_apply_url(
                "https://jobs.lever.co/wattpad/27d282b1-1d8e-4aa7-9886-e48e897edd2f/apply"
            )
        )
        self.assertTrue(is_valid_apply_url("https://boards.greenhouse.io/x/jobs/1"))
        self.assertTrue(
            is_career_page_verified(
                "https://jobs.lever.co/wattpad/27d282b1-1d8e-4aa7-9886-e48e897edd2f/apply"
            )
        )

    def test_rejects_generic_careers_hub(self):
        self.assertFalse(is_job_specific_apply_url("https://jobs.lever.co/wattpad"))
        self.assertFalse(is_job_specific_apply_url("https://boards.greenhouse.io/acme/jobs"))
        # Employer-hosted Greenhouse links identify the posting via gh_jid.
        self.assertTrue(
            is_job_specific_apply_url(
                "https://instacart.careers/job/?gh_jid=7514505002"
            )
        )
        self.assertFalse(
            is_job_specific_apply_url("https://instacart.careers/job/?gh_jid=abc")
        )
        self.assertFalse(is_valid_apply_url("https://example.com/careers"))

    def test_rejects_affiliate(self):
        self.assertFalse(is_valid_apply_url("https://www.whatjobs.com/jobs/foo"))
        self.assertFalse(is_career_page_verified("https://www.whatjobs.com/jobs/foo"))

    def test_rejects_empty_and_non_http(self):
        self.assertFalse(is_valid_apply_url(None))
        self.assertFalse(is_valid_apply_url(""))
        self.assertFalse(is_valid_apply_url("ftp://example.com/x"))
        self.assertFalse(is_valid_apply_url("not-a-url"))

    def test_apply_links_match_card_order(self):
        jobs = [
            _showcase(
                company="Wattpad",
                apply_url="https://jobs.lever.co/wattpad/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/apply",
            ),
            _showcase(
                company="PointClickCare",
                apply_url="https://jobs.lever.co/pointclickcare/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb/apply",
            ),
        ]
        line = render_apply_links_line(jobs)
        self.assertTrue(line.startswith("**Apply directly:**"))
        self.assertIn(
            "[1. Wattpad ↗](https://jobs.lever.co/wattpad/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/apply)",
            line,
        )
        self.assertIn(
            "[2. PointClickCare ↗](https://jobs.lever.co/pointclickcare/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb/apply)",
            line,
        )
        self.assertLess(line.index("1. Wattpad"), line.index("2. PointClickCare"))


class TestDateLabeling(unittest.TestCase):
    def test_verified_fallback_never_says_today(self):
        label = verified_date_label("2026-10-29", today=NOW)
        self.assertNotIn("today", label.casefold())
        self.assertEqual(label, "Verified 2026-10-29")

    def test_discovered_today_only_when_flag_true(self):
        self.assertEqual(
            discovery_date_label(discovered_today=True, verified_at="2026-10-29", today=NOW),
            "Discovered Today",
        )
        self.assertEqual(
            discovery_date_label(discovered_today=False, verified_at="2026-10-28", today=NOW),
            "Verified 2026-10-28",
        )

    def test_section_uses_per_job_freshness(self):
        jobs = [
            _showcase(discovered_today=False, verified_at="2026-10-28"),
            _showcase(
                company="NewCo",
                title="Staff Software Engineer",
                apply_url="https://jobs.lever.co/newco/cccccccc-cccc-cccc-cccc-cccccccccccc/apply",
                discovered_today=True,
                verified_at="2026-10-29",
                first_seen="2026-10-29",
                rank_cad=190000,
                salary_max=190000,
            ),
        ]
        md = render_section(jobs, generated_at=NOW, today=NOW)
        svg = render_dashboard_svg(jobs, today=NOW, generated_at=NOW)
        self.assertIn("Top 5 High-Paying Jobs Discovered Today", md)
        self.assertNotIn("| # | Role |", md)
        self.assertIn("Verified 2026-10-28", svg)
        self.assertIn("Discovered Today", svg)
        self.assertIn("Get Started with GitHired", md)
        self.assertIn("assets/showcase/top-paying-jobs.svg", md)

    def test_select_marks_discovered_today_from_first_seen(self):
        rows = [
            _job(
                first_seen="2026-10-29T08:00:00Z",
                last_seen="2026-10-29T12:00:00Z",
                company="Fresh",
            ),
            _job(
                first_seen="2026-10-20T08:00:00Z",
                last_seen="2026-10-28T12:00:00Z",
                company="Older",
                apply_url="https://jobs.lever.co/older/1",
                salary_max=160000,
            ),
        ]
        selected = select_top_paying_jobs(rows, limit=5, now=NOW)
        by_co = {j.company: j for j in selected}
        self.assertTrue(by_co["Fresh"].discovered_today)
        self.assertFalse(by_co["Older"].discovered_today)


class TestRanking(unittest.TestCase):
    def test_ranks_by_cad_comparable_high(self):
        rows = [
            _job(company="Low", salary_min=100_000, salary_max=120_000, salary_currency="CAD"),
            _job(
                company="USDHigh",
                salary_min=200_000,
                salary_max=200_000,
                salary_currency="USD",
                apply_url="https://jobs.lever.co/usd/1",
            ),
            _job(
                company="CadHigh",
                salary_min=240_000,
                salary_max=280_000,
                salary_currency="CAD",
                apply_url="https://jobs.ashbyhq.com/cad/1",
                title="Head of Engineering",
            ),
        ]
        selected = select_top_paying_jobs(rows, limit=5, now=NOW)
        self.assertEqual([j.company for j in selected], ["CadHigh", "USDHigh", "Low"])

    def test_excludes_geo_ineligible_and_stale_and_removed(self):
        rows = [
            _job(company="USOnly", location_raw="Remote - US"),
            _job(company="Stale", last_seen="2026-01-01T00:00:00Z"),
            _job(company="Gone", removed_at="2026-10-20T00:00:00Z"),
            _job(company="Ok", salary_max=160_000),
        ]
        selected = select_top_paying_jobs(rows, limit=5, max_age_days=14, now=NOW)
        self.assertEqual([j.company for j in selected], ["Ok"])

    def test_excludes_undisclosed_and_non_engineering(self):
        rows = [
            _job(company="NoPay"),
            _job(company="FP&A", title="Director, Commercial FP&A"),
            _job(company="Eng", title="Senior Software Engineer", salary_max=170_000),
        ]
        rows[0]["salary_min"] = None
        rows[0]["salary_max"] = None
        selected = select_top_paying_jobs(rows, limit=5, now=NOW)
        self.assertEqual([j.company for j in selected], ["Eng"])

    def test_dedupes_company_title(self):
        rows = [
            _job(company="Dup", salary_max=170_000, apply_url="https://jobs.lever.co/a/1"),
            _job(company="Dup", salary_max=190_000, apply_url="https://jobs.lever.co/a/2"),
        ]
        selected = select_top_paying_jobs(rows, limit=5, now=NOW)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0].salary_max, 190_000)

    def test_returns_fewer_than_five(self):
        rows = [_job(company="Only", salary_max=155_000)]
        selected = select_top_paying_jobs(rows, limit=5, now=NOW)
        self.assertEqual(len(selected), 1)


class TestSvgAndReadme(unittest.TestCase):
    def test_svg_looks_like_app_ui(self):
        jobs = [
            _showcase(
                title="Head of Engineering",
                company="Wattpad",
                salary_min=240000,
                salary_max=280000,
                discovered_today=True,
                verified_at="2026-10-29",
            )
        ]
        svg = render_dashboard_svg(jobs, today=NOW, generated_at=NOW)
        self.assertTrue('fill="#FFFFFF"' in svg or "ghBg" in svg)
        self.assertIn("Top 5 High-Paying Jobs Discovered Today", svg)
        self.assertIn("CAD 240,000", svg)
        self.assertIn("#168A43", svg)  # deep green salary / readable accents
        self.assertIn("#65E52B", svg)  # electric green accent
        self.assertNotIn("Apply →", svg)
        self.assertIn("Apply below ↓", svg)
        self.assertIn("Discovered and verified by GitHired", svg)
        self.assertIn("Wattpad", svg)

    def test_replace_section_only(self):
        original = (
            "# Title\n\nIntro\n\n"
            f"{START_MARKER}\nold\n{END_MARKER}\n\n"
            "## Docs\nkeep me\n"
        )
        new = render_section([], generated_at=NOW)
        updated = replace_section(original, new)
        self.assertIn("## Docs\nkeep me", updated)
        self.assertIn("Intro", updated)
        self.assertNotIn("\nold\n", updated)
        self.assertIn(START_MARKER, updated)
        self.assertIn(END_MARKER, updated)

    def test_missing_markers_raise(self):
        with self.assertRaisesRegex(ValueError, "markers"):
            replace_section("# no markers\n", render_section([]))

    def test_update_readme_writes_svg(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            jobs = [_showcase()]
            readme = tmp_path / "README.md"
            readme.write_text(
                f"# X\n\n{START_MARKER}\nplaceholder\n{END_MARKER}\n\n## Tail\n",
                encoding="utf-8",
            )
            svg = tmp_path / "assets" / "showcase" / "top-paying-jobs.svg"
            self.assertTrue(update_readme_file(readme, jobs, generated_at=NOW, svg_path=svg))
            self.assertTrue(svg.is_file())
            text = readme.read_text(encoding="utf-8")
            self.assertIn("Acme", text)
            self.assertIn("## Tail", text)
            self.assertIn("**Apply directly:**", text)
            self.assertIn("[1. Acme ↗](https://boards.greenhouse.io/acme/jobs/1)", text)
            self.assertNotIn("Apply →", svg.read_text(encoding="utf-8"))
            self.assertIn("Apply below ↓", svg.read_text(encoding="utf-8"))
            self.assertNotIn("| # | Role |", text)
            self.assertIn("CAD 150,000–180,000", svg.read_text(encoding="utf-8"))


class TestFailureHandling(unittest.TestCase):
    def test_preserves_prior_on_empty_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            snap = tmp_path / "snap.json"
            readme = tmp_path / "README.md"
            prior_jobs = [_showcase(company="Kept", verified_at="2026-10-20")]
            from jobseek.showcase.top_paying import snapshot_payload
            from jobseek.showcase.refresh import write_snapshot

            prior = snapshot_payload(
                prior_jobs,
                generated_at=datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc),
            )
            write_snapshot(snap, prior)
            readme.write_text(
                f"# H\n{START_MARKER}\nKept section\n{END_MARKER}\n",
                encoding="utf-8",
            )
            result = refresh_readme(
                readme_path=readme,
                snapshot_path=snap,
                jobs_rows=[],
                now=NOW,
            )
            self.assertTrue(result["preserved_prior"])
            self.assertFalse(result["wrote_snapshot"])
            self.assertEqual(result["count"], 1)
            self.assertIn("2026-10-20", result["generated_at"])
            self.assertIn("Kept section", readme.read_text(encoding="utf-8"))

    def test_preserves_prior_on_selection_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            snap = tmp_path / "snap.json"
            readme = tmp_path / "README.md"
            from jobseek.showcase.top_paying import snapshot_payload
            from jobseek.showcase.refresh import write_snapshot
            import jobseek.showcase.refresh as refresh_mod

            prior = snapshot_payload(
                [_showcase(company="Prior", verified_at="2026-10-15")],
                generated_at=datetime(2026, 10, 15, tzinfo=timezone.utc),
            )
            write_snapshot(snap, prior)
            readme.write_text(f"{START_MARKER}\nx\n{END_MARKER}\n", encoding="utf-8")

            def boom(*_a, **_k):
                raise RuntimeError("db exploded")

            with mock.patch.object(refresh_mod, "select_top_paying_jobs", boom):
                result = refresh_readme(
                    readme_path=readme,
                    snapshot_path=snap,
                    jobs_rows=[_job()],
                    now=NOW,
                )
            self.assertFalse(result["ok"])
            self.assertTrue(result["preserved_prior"])
            self.assertIn("2026-10-15", result["generated_at"])

    def test_empty_overwrite_when_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            snap = tmp_path / "snap.json"
            readme = tmp_path / "README.md"
            from jobseek.showcase.top_paying import snapshot_payload
            from jobseek.showcase.refresh import write_snapshot

            write_snapshot(
                snap,
                snapshot_payload(
                    [_showcase(company="Old", verified_at="2026-10-01")],
                    generated_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
                ),
            )
            readme.write_text(f"# R\n{START_MARKER}\nold\n{END_MARKER}\n", encoding="utf-8")
            result = refresh_readme(
                readme_path=readme,
                snapshot_path=snap,
                jobs_rows=[],
                now=NOW,
                allow_empty_overwrite=True,
            )
            self.assertTrue(result["wrote_snapshot"])
            self.assertEqual(result["count"], 0)
            self.assertIn("No qualifying", readme.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
