"""Bank of Canada USD→CAD resolution for dataset exports."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from jobseek.api_snapshot import build_api_snapshot
from jobseek.fx_usd_cad import (
    DEFAULT_USD_TO_CAD,
    SOURCE_BANK_OF_CANADA,
    SOURCE_DEFAULT,
    SOURCE_PRIOR_SNAPSHOT,
    UsdCadRate,
    fetch_boc_usd_to_cad,
    parse_boc_observations,
    read_prior_snapshot_rate,
    resolve_export_usd_to_cad,
    validate_usd_to_cad,
)
from jobseek.http_client import HttpResponse
from jobseek.public_shortlist.export import (
    build_public_snapshot,
    select_public_jobs,
)


def _iso_days_ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _raw_job(**kwargs):
    base = {
        "title": "Senior Software Engineer",
        "company": "Acme",
        "location_raw": "Remote - Canada",
        "description": "Build Python services. Remote in Canada.",
        "description_complete": 1,
        "url": "https://boards.greenhouse.io/acme/jobs/2001",
        "apply_url": "https://boards.greenhouse.io/acme/jobs/2001",
        "source": "greenhouse",
        "ats_provider": "greenhouse",
        "ats_job_id": "2001",
        "salary_min": 100_000,
        "salary_max": 120_000,
        "salary_currency": "USD",
        "first_seen": _iso_days_ago(2),
        "last_seen": _iso_days_ago(1),
        "removed_at": None,
    }
    base.update(kwargs)
    return base


class ValidateUsdToCadTests(unittest.TestCase):
    def test_accepts_sane_finite(self):
        self.assertEqual(validate_usd_to_cad(1.35), 1.35)
        self.assertEqual(validate_usd_to_cad("1.4339"), 1.4339)
        self.assertEqual(validate_usd_to_cad(1.0), 1.0)
        self.assertEqual(validate_usd_to_cad(2.0), 2.0)

    def test_rejects_malformed_and_out_of_range(self):
        for bad in (None, "", "x", True, [], {}, float("nan"), float("inf"), -1, 0, 0.5, 2.01, 99):
            with self.subTest(bad=bad):
                self.assertIsNone(validate_usd_to_cad(bad))


class ParseBocObservationsTests(unittest.TestCase):
    def test_latest_date_wins_regardless_of_order(self):
        payload = {
            "observations": [
                {"d": "2026-12-24", "FXUSDCAD": {"v": "1.4339"}},
                {"d": "2026-12-23", "FXUSDCAD": {"v": "1.4000"}},
                {"d": "2026-12-22", "FXUSDCAD": {"v": "1.4100"}},
            ]
        }
        # Reverse chronological already latest-first — also try shuffled.
        shuffled = {
            "observations": [
                {"d": "2026-12-22", "FXUSDCAD": {"v": "1.4100"}},
                {"d": "2026-12-24", "FXUSDCAD": {"v": "1.4339"}},
                {"d": "2026-12-23", "FXUSDCAD": {"v": "1.4000"}},
            ]
        }
        for body in (payload, shuffled):
            got = parse_boc_observations(body)
            self.assertIsNotNone(got)
            assert got is not None
            self.assertEqual(got.date, "2026-12-24")
            self.assertAlmostEqual(got.rate, 1.4339)
            self.assertEqual(got.source, SOURCE_BANK_OF_CANADA)

    def test_skips_malformed_rows_and_picks_valid_latest(self):
        payload = {
            "observations": [
                {"d": "2026-12-25", "FXUSDCAD": {"v": "not-a-number"}},
                {"d": "2026-12-24", "FXUSDCAD": {"v": "9.99"}},  # out of range
                {"d": "2026-12-23", "FXUSDCAD": {"v": "1.42"}},
                {"d": None, "FXUSDCAD": {"v": "1.50"}},
                "garbage",
            ]
        }
        got = parse_boc_observations(payload)
        self.assertIsNotNone(got)
        assert got is not None
        self.assertEqual(got.date, "2026-12-23")
        self.assertAlmostEqual(got.rate, 1.42)

    def test_empty_or_invalid_payload(self):
        self.assertIsNone(parse_boc_observations(None))
        self.assertIsNone(parse_boc_observations({}))
        self.assertIsNone(parse_boc_observations({"observations": []}))
        self.assertIsNone(
            parse_boc_observations(
                {"observations": [{"d": "2026-12-24", "FXUSDCAD": {"v": "0.5"}}]}
            )
        )


class PriorSnapshotAndResolveTests(unittest.TestCase):
    def test_read_prior_snapshot_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.snapshot.json"
            path.write_text(
                json.dumps({"usd_to_cad": 1.41, "usd_to_cad_date": "2026-12-20"}),
                encoding="utf-8",
            )
            got = read_prior_snapshot_rate(path)
            self.assertIsNotNone(got)
            assert got is not None
            self.assertAlmostEqual(got.rate, 1.41)
            self.assertEqual(got.source, SOURCE_PRIOR_SNAPSHOT)
            self.assertEqual(got.date, "2026-12-20")

    def test_prior_snapshot_rejects_bad_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.snapshot.json"
            path.write_text(json.dumps({"usd_to_cad": 0.2}), encoding="utf-8")
            self.assertIsNone(read_prior_snapshot_rate(path))
            self.assertIsNone(read_prior_snapshot_rate(Path(tmp) / "missing.json"))

    def test_resolve_falls_back_to_prior_then_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.snapshot.json"
            path.write_text(json.dumps({"usd_to_cad": 1.44}), encoding="utf-8")

            def boom():
                raise RuntimeError("network down")

            prior = resolve_export_usd_to_cad(prior_snapshot_path=path, fetch=boom)
            self.assertAlmostEqual(prior.rate, 1.44)
            self.assertEqual(prior.source, SOURCE_PRIOR_SNAPSHOT)

            default = resolve_export_usd_to_cad(
                prior_snapshot_path=Path(tmp) / "nope.json",
                fetch=lambda: None,
            )
            self.assertAlmostEqual(default.rate, DEFAULT_USD_TO_CAD)
            self.assertEqual(default.source, SOURCE_DEFAULT)

    def test_resolve_prefers_bank_of_canada(self):
        boc = UsdCadRate(rate=1.4339, source=SOURCE_BANK_OF_CANADA, date="2026-12-24")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.snapshot.json"
            path.write_text(json.dumps({"usd_to_cad": 1.10}), encoding="utf-8")
            got = resolve_export_usd_to_cad(
                prior_snapshot_path=path, fetch=lambda: boc
            )
            self.assertAlmostEqual(got.rate, 1.4339)
            self.assertEqual(got.source, SOURCE_BANK_OF_CANADA)
            self.assertEqual(got.date, "2026-12-24")

    def test_fetch_http_failure_returns_none(self):
        client = MagicMock()
        client.get.side_effect = RuntimeError("GET failed")
        self.assertIsNone(fetch_boc_usd_to_cad(client=client))

        client2 = MagicMock()
        client2.get.return_value = HttpResponse(503, "nope", "https://example.test")
        self.assertIsNone(fetch_boc_usd_to_cad(client=client2))

    def test_fetch_timeout_falls_through_resolve(self):
        with patch(
            "jobseek.fx_usd_cad.fetch_boc_usd_to_cad",
            side_effect=TimeoutError("timed out"),
        ):
            # resolve catches raise from custom fetch; default fetch path uses wrapper
            got = resolve_export_usd_to_cad(
                prior_snapshot_path=None,
                fetch=lambda: (_ for _ in ()).throw(TimeoutError("timed out")),
            )
            self.assertAlmostEqual(got.rate, DEFAULT_USD_TO_CAD)
            self.assertEqual(got.source, SOURCE_DEFAULT)


class ExportConsistencyTests(unittest.TestCase):
    def test_one_consistent_rate_across_public_and_api_dataset(self):
        fx = 1.4339
        jobs = [
            _raw_job(),
            _raw_job(
                title="Staff Software Engineer",
                company="CadCo",
                salary_min=150_000,
                salary_max=180_000,
                salary_currency="CAD",
                url="https://boards.greenhouse.io/cadco/jobs/3001",
                apply_url="https://boards.greenhouse.io/cadco/jobs/3001",
                ats_job_id="3001",
            ),
        ]
        selected = select_public_jobs(jobs, limit=10, usd_to_cad=fx)
        self.assertEqual(len(selected), 2)
        usd = next(j for j in selected if j.salary_currency == "USD")
        cad = next(j for j in selected if j.salary_currency == "CAD")
        # USD converted with the passed rate; original band unchanged.
        self.assertEqual(usd.salary_min, 100_000.0)
        self.assertEqual(usd.salary_max, 120_000.0)
        self.assertAlmostEqual(usd.salary_max_cad or 0, 120_000 * fx)
        # CAD salaries unchanged (no FX).
        self.assertEqual(cad.salary_min, 150_000.0)
        self.assertEqual(cad.salary_max, 180_000.0)
        self.assertAlmostEqual(cad.salary_max_cad or 0, 180_000.0)

        public = build_public_snapshot(
            selected,
            usd_to_cad=fx,
            usd_to_cad_date="2026-12-24",
            usd_to_cad_source=SOURCE_BANK_OF_CANADA,
        )
        self.assertAlmostEqual(public["usd_to_cad"], fx)
        self.assertEqual(public["usd_to_cad_date"], "2026-12-24")
        self.assertEqual(public["usd_to_cad_source"], SOURCE_BANK_OF_CANADA)

        api = build_api_snapshot(
            jobs,
            limit=10,
            usd_to_cad=fx,
            usd_to_cad_date="2026-12-24",
            usd_to_cad_source=SOURCE_BANK_OF_CANADA,
        )
        self.assertAlmostEqual(api["usd_to_cad"], fx)
        self.assertAlmostEqual(api["salary_policy"]["usd_to_cad"], fx)
        self.assertEqual(api["usd_to_cad_source"], SOURCE_BANK_OF_CANADA)
        api_usd = next(j for j in api["jobs"] if j["salary_currency"] == "USD")
        api_cad = next(j for j in api["jobs"] if j["salary_currency"] == "CAD")
        self.assertEqual(api_usd["salary_min"], 100_000.0)
        self.assertEqual(api_usd["salary_max"], 120_000.0)
        self.assertAlmostEqual(api_usd["salary_max_cad"] or 0, 120_000 * fx)
        self.assertEqual(api_cad["salary_min"], 150_000.0)
        self.assertEqual(api_cad["salary_max"], 180_000.0)
        self.assertAlmostEqual(api_cad["salary_max_cad"] or 0, 180_000.0)

    def test_library_default_stays_offline_1_35(self):
        jobs = [_raw_job()]
        selected = select_public_jobs(jobs, limit=5)
        self.assertAlmostEqual(selected[0].salary_max_cad or 0, 120_000 * 1.35)
        snap = build_public_snapshot(selected)
        self.assertEqual(snap["usd_to_cad"], 1.35)
        self.assertNotIn("usd_to_cad_source", snap)
        api = build_api_snapshot(jobs, limit=5)
        self.assertEqual(api["usd_to_cad"], 1.35)
        self.assertEqual(api["salary_policy"]["usd_to_cad"], 1.35)

    def test_slimming_preserves_passed_rate(self):
        jobs = [
            _raw_job(
                title=f"Software Engineer {i}",
                company=f"Co{i}",
                url=f"https://boards.greenhouse.io/co{i}/jobs/{4000 + i}",
                apply_url=f"https://boards.greenhouse.io/co{i}/jobs/{4000 + i}",
                ats_job_id=str(4000 + i),
                description=("Build with Python TypeScript. " * 200),
                salary_currency="USD",
                salary_min=100_000,
                salary_max=110_000,
            )
            for i in range(40)
        ]
        fx = 1.401
        tiny = build_api_snapshot(jobs, limit=100, max_bytes=25_000, usd_to_cad=fx)
        self.assertAlmostEqual(tiny["usd_to_cad"], fx)
        self.assertAlmostEqual(tiny["salary_policy"]["usd_to_cad"], fx)
        for j in tiny["jobs"]:
            if j.get("salary_currency") == "USD" and j.get("salary_max") is not None:
                self.assertTrue(
                    math.isclose(
                        float(j["salary_max_cad"]),
                        float(j["salary_max"]) * fx,
                        rel_tol=1e-9,
                    )
                )


if __name__ == "__main__":
    unittest.main()
