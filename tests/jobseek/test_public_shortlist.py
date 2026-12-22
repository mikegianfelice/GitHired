"""Public shortlist export: schema, geo labels, privacy, Pages base-path assets."""

from __future__ import annotations

import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from jobseek.public_shortlist.export import (
    PUBLIC_SEARCH,
    _stable_id,
    assert_public_payload_safe,
    build_public_snapshot,
    select_public_jobs,
    write_public_site,
)

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site"
# Relative clock so export-script smoke tests (no injected now) stay inside the
# 21-day max_age window regardless of when CI runs. Pin to midday UTC so
# first_seen = now-4h cannot cross the UTC date boundary (which made
# discovered_today false for ~4h after midnight and failed CI).
NOW = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
_FIRST_SEEN = (NOW - timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
_LAST_SEEN = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _job(**overrides):
    base = {
        "title": "Senior Software Engineer",
        "company": "ExampleCo",
        "location_raw": "Remote - Canada",
        "description": "Remote in Canada. Python TypeScript. Build platforms." + (" x" * 40),
        "description_complete": 1,
        "url": "https://boards.greenhouse.io/exampleco/jobs/12345",
        "apply_url": "https://boards.greenhouse.io/exampleco/jobs/12345",
        "source": "greenhouse",
        "ats_provider": "greenhouse",
        "first_seen": _FIRST_SEEN,
        "last_seen": _LAST_SEEN,
        "salary_min": 150000,
        "salary_max": 180000,
        "salary_currency": "CAD",
        "removed_at": None,
    }
    base.update(overrides)
    return base


class PublicShortlistSelectTests(unittest.TestCase):
    def test_selects_eligible_engineering_jobs(self):
        jobs = select_public_jobs(
            [_job(title="Senior Software Engineer (Python)")],
            limit=10,
            now=NOW,
        )
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertTrue(j.verified)
        self.assertEqual(j.work_arrangement, "remote")
        self.assertEqual(j.remote_scope, "canada")
        self.assertTrue(j.salary_available)
        self.assertTrue(j.discovered_today)
        self.assertIn("Python", j.technologies)

    def test_city_only_canada_eligible_but_arrangement_unspecified(self):
        """City-only locations stay eligible under onsite mode without inventing onsite."""
        jobs = select_public_jobs(
            [
                _job(
                    location_raw="Toronto, Canada",
                    title="Software Engineer",
                    description=(
                        "Join our Toronto engineering team building products. "
                        "Python TypeScript." + (" y" * 40)
                    ),
                    url="https://boards.greenhouse.io/exampleco/jobs/toronto-1",
                    apply_url="https://boards.greenhouse.io/exampleco/jobs/toronto-1",
                )
            ],
            limit=10,
            now=NOW,
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].work_arrangement, "unspecified")

    def test_city_only_explicit_hybrid_description_wins(self):
        jobs = select_public_jobs(
            [
                _job(
                    location_raw="Vancouver, Canada",
                    title="Software Engineer",
                    description=(
                        "This is a hybrid position based in Vancouver. "
                        "Python TypeScript." + (" y" * 40)
                    ),
                    url="https://boards.greenhouse.io/exampleco/jobs/van-1",
                    apply_url="https://boards.greenhouse.io/exampleco/jobs/van-1",
                )
            ],
            limit=10,
            now=NOW,
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].work_arrangement, "hybrid")

    def test_rejects_uncertain_us_remote(self):
        jobs = select_public_jobs(
            [
                _job(
                    location_raw="Remote, USA",
                    title="Software Engineer",
                    description="Remote within the United States only. Python." + (" z" * 40),
                    url="https://boards.greenhouse.io/exampleco/jobs/999",
                    apply_url="https://boards.greenhouse.io/exampleco/jobs/999",
                )
            ],
            limit=10,
            now=NOW,
        )
        self.assertEqual(jobs, [])

    def test_rejects_affiliate_urls(self):
        jobs = select_public_jobs(
            [
                _job(
                    url="https://www.whatjobs.com/job/abc",
                    apply_url="https://www.whatjobs.com/job/abc",
                )
            ],
            limit=10,
            now=NOW,
        )
        self.assertEqual(jobs, [])

    def test_rejects_incomplete_descriptions(self):
        jobs = select_public_jobs(
            [_job(description_complete=0, description="short")],
            limit=10,
            now=NOW,
        )
        self.assertEqual(jobs, [])

    def test_missing_salary_still_eligible(self):
        jobs = select_public_jobs(
            [
                _job(
                    salary_min=None,
                    salary_max=None,
                    salary_currency=None,
                    title="Platform Engineer",
                    url="https://jobs.ashbyhq.com/example/job/abc-123",
                    apply_url="https://jobs.ashbyhq.com/example/job/abc-123",
                )
            ],
            limit=10,
            now=NOW,
        )
        self.assertEqual(len(jobs), 1)
        self.assertFalse(jobs[0].salary_available)

    def test_province_remote_not_labeled_canada_wide(self):
        jobs = select_public_jobs(
            [
                _job(
                    location_raw="Remote - Ontario",
                    title="Senior Backend Engineer",
                    url="https://jobs.lever.co/example/abcdef12-3456-7890-abcd-ef1234567890",
                    apply_url="https://jobs.lever.co/example/abcdef12-3456-7890-abcd-ef1234567890",
                    description="Remote within Ontario, Canada. Python." + (" y" * 40),
                )
            ],
            limit=10,
            now=NOW,
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].remote_scope, "province")
        self.assertEqual(jobs[0].province, "ON")

    def test_stale_jobs_excluded(self):
        jobs = select_public_jobs(
            [_job(last_seen="2025-01-01T00:00:00Z", first_seen="2025-01-01T00:00:00Z")],
            limit=10,
            max_age_days=21,
            now=NOW,
        )
        self.assertEqual(jobs, [])

    def test_off_track_titles_excluded(self):
        jobs = select_public_jobs(
            [
                _job(
                    title="Account Executive",
                    url="https://boards.greenhouse.io/exampleco/jobs/55",
                    apply_url="https://boards.greenhouse.io/exampleco/jobs/55",
                )
            ],
            limit=10,
            now=NOW,
        )
        self.assertEqual(jobs, [])

    def test_discovered_today_false_when_first_seen_older(self):
        older_first = (NOW - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        recent_last = (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        jobs = select_public_jobs(
            [_job(first_seen=older_first, last_seen=recent_last)],
            limit=10,
            now=NOW,
        )
        self.assertEqual(len(jobs), 1)
        self.assertFalse(jobs[0].discovered_today)

    def test_distinct_requisitions_same_title_different_cities_both_export(self):
        """Intact-style twins: same title, different cities/req ids — both survive."""
        montreal = _job(
            company="Intact",
            title="AI Developer",
            ats_provider="paradox",
            ats_job_id="R157074",
            location_raw="Montréal, Quebec, Canada",
            description=(
                "Hybrid AI Developer role in Montréal, Canada. Python ML."
                + (" x" * 40)
            ),
            url="https://careers.intactfc.com/ai-developer/job/R157074",
            apply_url=(
                "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/"
                "Montral-Quebec-CAN/AI-Developer_R157074"
            ),
            source="paradox",
        )
        toronto = _job(
            company="Intact",
            title="AI Developer",
            ats_provider="paradox",
            ats_job_id="R157089",
            location_raw="Toronto, Ontario, Canada",
            description=(
                "Hybrid AI Developer role in Toronto, Canada. Python ML."
                + (" y" * 40)
            ),
            url="https://careers.intactfc.com/ai-developer/job/R157089",
            apply_url=(
                "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/"
                "Toronto-Ontario-CAN/AI-Developer_R157089"
            ),
            source="paradox",
        )
        selected = select_public_jobs([montreal, toronto], limit=10, now=NOW)
        self.assertEqual(len(selected), 2)
        self.assertEqual({j.title for j in selected}, {"AI Developer"})
        urls = {j.apply_url for j in selected}
        self.assertTrue(any("R157074" in u for u in urls))
        self.assertTrue(any("R157089" in u for u in urls))

    def test_same_requisition_across_workday_and_paradox_dedupes(self):
        """Same company+requisition from Workday and Paradox → one exported job."""
        workday = _job(
            company="Intact",
            title="Senior AI Developer",
            ats_provider="workday",
            ats_job_id="R156843",
            location_raw="Toronto, Ontario, Canada",
            description=(
                "Senior AI Developer in Toronto, Canada. Python PyTorch."
                + (" a" * 40)
            ),
            url=(
                "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/"
                "Toronto-Ontario-CAN/Senior-AI-Developer_R156843"
            ),
            apply_url=(
                "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/"
                "Toronto-Ontario-CAN/Senior-AI-Developer_R156843"
            ),
            source="workday",
            salary_min=140000,
            salary_max=170000,
        )
        paradox = _job(
            company="Intact",
            title="Senior AI Developer",
            ats_provider="paradox",
            ats_job_id="R156843",
            location_raw="Toronto, Ontario, Canada",
            description=(
                "Senior AI Developer in Toronto, Canada. Python PyTorch."
                + (" b" * 40)
            ),
            url="https://careers.intactfc.com/senior-ai-developer/job/R156843",
            apply_url=(
                "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/"
                "Toronto-Ontario-CAN/Senior-AI-Developer_R156843/apply"
            ),
            source="paradox",
            salary_min=140000,
            salary_max=175000,
        )
        selected = select_public_jobs([workday, paradox], limit=10, now=NOW)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0].title, "Senior AI Developer")
        # Prefer the higher salary_max after sort; /apply suffix stripped.
        self.assertEqual(selected[0].salary_max, 175000)
        self.assertFalse(selected[0].apply_url.rstrip("/").casefold().endswith("/apply"))

    def test_public_id_stable_across_workday_apply_suffix(self):
        """Paradox /apply suffix must not churn public ids vs historical Workday."""
        company = "Intact"
        title = "Director, Software Engineering, Mobile"
        base = (
            "https://intactfc.wd3.myworkdayjobs.com/intactfc/job/"
            "Montral-Quebec-CAN/Director--Software-Engineering--Mobile_R156948"
        )
        without = _stable_id(company, title, base)
        with_apply = _stable_id(company, title, base + "/apply")
        self.assertEqual(without, with_apply)
        self.assertEqual(without, "61b41383cf59f76e")
        # Lever /apply must remain part of the id (unaffected jobs stay stable).
        lever = "https://jobs.lever.co/acme/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/apply"
        lever_base = lever[: -len("/apply")]
        self.assertNotEqual(
            _stable_id("Acme", "Engineer", lever),
            _stable_id("Acme", "Engineer", lever_base),
        )


class PublicShortlistSnapshotTests(unittest.TestCase):
    def test_snapshot_schema_and_privacy(self):
        selected = select_public_jobs([_job()], limit=5, now=NOW)
        snap = build_public_snapshot(selected, generated_at=NOW, limit=300)
        self.assertEqual(snap["schema_version"], 2)
        self.assertEqual(snap["count"], 1)
        self.assertIn("salary_max_cad", snap["jobs"][0])
        self.assertEqual(snap["jobs"][0]["salary_max_cad"], 180000.0)
        self.assertNotIn("description", snap["jobs"][0])
        self.assertNotIn("overall", snap["jobs"][0])
        assert_public_payload_safe(snap)

    def test_usd_salary_max_cad_conversion(self):
        selected = select_public_jobs(
            [
                _job(
                    salary_min=100000,
                    salary_max=120000,
                    salary_currency="USD",
                    url="https://boards.greenhouse.io/exampleco/jobs/888",
                    apply_url="https://boards.greenhouse.io/exampleco/jobs/888",
                )
            ],
            limit=5,
            now=NOW,
        )
        self.assertEqual(len(selected), 1)
        self.assertAlmostEqual(selected[0].salary_max_cad or 0, 120000 * 1.35)
        snap = build_public_snapshot(selected, generated_at=NOW)
        self.assertEqual(snap["usd_to_cad"], 1.35)

    def test_forbidden_fields_rejected(self):
        with self.assertRaises(ValueError):
            assert_public_payload_safe({"jobs": [{"email": "a@b.c"}]})

    def test_preserve_previous_on_empty(self):
        selected = select_public_jobs([_job()], limit=5, now=NOW)
        good = build_public_snapshot(selected, generated_at=NOW)
        empty = build_public_snapshot([], generated_at=NOW)
        with TemporaryDirectory() as tmp:
            site = Path(tmp)
            write_public_site(good, site, preserve_on_empty=True)
            meta = write_public_site(empty, site, preserve_on_empty=True)
            self.assertTrue(meta["preserved_previous"])
            data = json.loads((site / "jobs.json").read_text(encoding="utf-8"))
            self.assertEqual(data["count"], 1)

    def test_malformed_salary_ignored(self):
        jobs = select_public_jobs(
            [_job(salary_min=12, salary_max=20, salary_currency="CAD")],
            limit=5,
            now=NOW,
        )
        self.assertEqual(len(jobs), 1)
        self.assertFalse(jobs[0].salary_available)


class PublicSiteStaticTests(unittest.TestCase):
    def test_site_files_exist(self):
        for name in (
            "index.html",
            "styles.css",
            "app.js",
            "match-engine.js",
            "resume.js",
            "jobs.json",
            ".nojekyll",
            "icon.png",
            "icon.svg",
        ):
            self.assertTrue((SITE / name).is_file(), name)

    def test_cloudflare_web_analytics_beacon_on_every_html_page(self):
        beacon = "static.cloudflareinsights.com/beacon.min.js"
        token = "604c685c7f7442f7b5110f06b400c410"
        pages = sorted(SITE.rglob("*.html"))
        self.assertGreaterEqual(len(pages), 5)
        for path in pages:
            html = path.read_text(encoding="utf-8")
            with self.subTest(path=str(path.relative_to(SITE))):
                self.assertIn(beacon, html)
                self.assertIn(token, html)
                self.assertLess(html.rfind(beacon), html.rfind("</body>"))
        privacy = (SITE / "privacy" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Cloudflare Web Analytics", privacy)

    def test_find_my_matches_nav_present(self):
        html = (SITE / "index.html").read_text(encoding="utf-8")
        self.assertIn("Find My Matches", html)
        self.assertIn("Minimum salary (CAD)", html)
        self.assertIn("Your résumé stays in this browser", html)
        self.assertIn("match-engine.js", html)
        self.assertIn("resume.js", html)

    def test_browse_filters_are_multiselect(self):
        html = (SITE / "index.html").read_text(encoding="utf-8")
        js = (SITE / "app.js").read_text(encoding="utf-8")
        for name in ("province", "arrangement", "seniority"):
            self.assertIn(f'data-filter="{name}"', html)
            self.assertIn(f"filter-{name}-panel", html)
            self.assertIn('aria-multiselectable="true"', html)
        self.assertIn("provinces:", js)
        self.assertIn("arrangements:", js)
        self.assertIn("seniorities:", js)
        self.assertNotIn('id="filter-province"', html)
        self.assertNotIn('id="filter-arrangement"', html)
        self.assertNotIn('id="filter-seniority"', html)

    def test_relative_assets_for_github_pages_base_path(self):
        html = (SITE / "index.html").read_text(encoding="utf-8")
        js = (SITE / "app.js").read_text(encoding="utf-8")
        # Relative href/src plus <base href="/"> so /from/<channel> attribution
        # paths still resolve CSS/JS/data at the site root.
        # Cache-busting query strings are allowed (styles.css?v=…).
        self.assertRegex(html, r'href="styles\.css(\?[^"]*)?"')
        self.assertRegex(html, r'src="app\.js(\?[^"]*)?"')
        self.assertNotIn('href="/styles.css"', html)
        self.assertIn('<base href="/"', html)
        self.assertIn('rel="canonical" href="https://githired.ca/"', html)
        self.assertIn("document.baseURI", js)
        self.assertIn("GitHiredPublic", js)

    def test_from_attribution_rewrite_and_robots(self):
        redirects = (SITE / "_redirects").read_text(encoding="utf-8")
        self.assertIn("/from/*", redirects)
        self.assertIn("/index.html", redirects)
        self.assertIn("200", redirects)
        robots = (SITE / "robots.txt").read_text(encoding="utf-8")
        self.assertIn("Disallow: /from/", robots)
        # /from/test must be a 200 attribution shell that loads the homepage in-place
        from_test = SITE / "from" / "test" / "index.html"
        self.assertTrue(from_test.is_file())
        body = from_test.read_text(encoding="utf-8")
        self.assertIn('rel="canonical" href="https://githired.ca/"', body)
        self.assertIn('fetch("/index.html"', body)
        self.assertIn('<base href="/"', body)

    def test_placeholder_jobs_json_safe(self):
        data = json.loads((SITE / "jobs.json").read_text(encoding="utf-8"))
        assert_public_payload_safe(data)
        self.assertEqual(data["count"], len(data["jobs"]))

    def test_public_search_has_no_salary_floor_gate(self):
        self.assertEqual((PUBLIC_SEARCH.get("salary") or {}).get("policy"), "none")


class PublicExportScriptSmokeTests(unittest.TestCase):
    def test_script_exports_fixture(self):
        import subprocess
        import sys

        fixture = [
            _job(
                url="https://boards.greenhouse.io/acme/jobs/777",
                apply_url="https://boards.greenhouse.io/acme/jobs/777",
            )
        ]
        with TemporaryDirectory() as tmp:
            jobs_path = Path(tmp) / "jobs.json"
            site = Path(tmp) / "site"
            site.mkdir()
            jobs_path.write_text(json.dumps(fixture), encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "export_public_shortlist.py"),
                    "--jobs-json",
                    str(jobs_path),
                    "--site-dir",
                    str(site),
                    "--limit",
                    "10",
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads((site / "jobs.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(out["count"], 1)


if __name__ == "__main__":
    unittest.main()
