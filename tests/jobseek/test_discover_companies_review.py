"""Tests for review-only company discovery (scripts/discover_companies.py)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import yaml

from jobseek.adapters.detector import Detection
from jobseek.companies.candidate_review import (
    index_configured_companies,
    load_seed_file,
    review_candidate,
    run_candidate_review,
    write_review_document,
)
from jobseek.models import RawJob


class _FetchResult:
    def __init__(self, jobs, raw_status=200, errors=None, request_key="k"):
        self.jobs = jobs
        self.raw_status = raw_status
        self.errors = errors or []
        self.request_key = request_key


class SeedLoadTests(unittest.TestCase):
    def test_load_candidates_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seed.yaml"
            path.write_text(
                yaml.safe_dump(
                    {
                        "candidates": [
                            {
                                "name": "Acme",
                                "careers_url": "https://jobs.lever.co/acme",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            rows = load_seed_file(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Acme")
        self.assertEqual(rows[0]["careers_url"], "https://jobs.lever.co/acme")

    def test_load_bare_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seed.yaml"
            path.write_text(
                yaml.safe_dump(
                    [{"name": "Beta", "careers_url": "https://jobs.ashbyhq.com/beta"}]
                ),
                encoding="utf-8",
            )
            rows = load_seed_file(path)
        self.assertEqual(rows[0]["ats"], None)
        self.assertEqual(rows[0]["name"], "Beta")


class ReviewCandidateTests(unittest.TestCase):
    def test_detect_from_url_without_http_and_recommend(self):
        client = MagicMock()
        jobs = [
            RawJob(
                company="Acme",
                title="Senior Software Engineer",
                url="https://jobs.lever.co/acme/1",
                source="lever",
                ats_provider="lever",
                location_raw="Toronto, ON, Canada",
            ),
            RawJob(
                company="Acme",
                title="Account Executive",
                url="https://jobs.lever.co/acme/2",
                source="lever",
                ats_provider="lever",
                location_raw="Toronto, ON, Canada",
            ),
        ]
        adapter = MagicMock()
        adapter.fetch_company.return_value = _FetchResult(jobs)
        adapters = {"lever": MagicMock(return_value=adapter)}

        result = review_candidate(
            {
                "name": "Acme Labs",
                "careers_url": "https://jobs.lever.co/acme",
            },
            client=client,
            configured={},
            adapters=adapters,
            probe=True,
        )
        self.assertEqual(result["ats"], "lever")
        self.assertEqual(result["board_token"], "acme")
        self.assertFalse(result["already_in_config"])
        self.assertTrue(result["recommend_enable"])
        self.assertEqual(result["auto_enable"], False)
        self.assertGreaterEqual(result["canada_track_matched"], 1)
        self.assertEqual(result["status"], "ok")
        # classify_host short-circuits; detect_careers_page should not be needed
        client.get.assert_not_called()

    def test_already_in_config_never_recommended(self):
        client = MagicMock()
        adapter = MagicMock()
        adapter.fetch_company.return_value = _FetchResult(
            [
                RawJob(
                    company="Intact",
                    title="Software Engineer",
                    url="https://example.com/1",
                    source="workday",
                    location_raw="Canada",
                )
            ]
        )
        adapters = {"workday": MagicMock(return_value=adapter)}
        configured = index_configured_companies(
            [
                {
                    "name": "Intact",
                    "ats": "workday",
                    "board_token": "host/intact/site",
                    "enabled": True,
                    "careers_url": "https://intact.wd3.myworkdayjobs.com/Intact",
                }
            ]
        )
        result = review_candidate(
            {
                "name": "Intact",
                "careers_url": "https://intact.wd3.myworkdayjobs.com/Intact",
                "ats": "workday",
                "board_token": "host/intact/site",
            },
            client=client,
            configured=configured,
            adapters=adapters,
            probe=True,
        )
        self.assertTrue(result["already_in_config"])
        self.assertFalse(result["recommend_enable"])

    def test_html_detection_path(self):
        client = MagicMock()
        detection = Detection(
            ats="greenhouse",
            board_token="newco",
            evidence_url="https://boards.greenhouse.io/newco",
            confidence="medium",
        )
        adapter = MagicMock()
        adapter.fetch_company.return_value = _FetchResult(
            [
                RawJob(
                    company="NewCo",
                    title="Data Engineer",
                    url="https://boards.greenhouse.io/newco/jobs/1",
                    source="greenhouse",
                    location_raw="Vancouver, BC",
                )
            ]
        )
        adapters = {"greenhouse": MagicMock(return_value=adapter)}
        result = review_candidate(
            {"name": "NewCo", "careers_url": "https://www.newco.com/careers"},
            client=client,
            configured={},
            adapters=adapters,
            probe=True,
            detect_fn=lambda url, c: detection,
        )
        self.assertEqual(result["ats"], "greenhouse")
        self.assertEqual(result["board_token"], "newco")
        self.assertTrue(result["recommend_enable"])

    def test_developer_advocate_not_track_matched(self):
        client = MagicMock()
        adapter = MagicMock()
        adapter.fetch_company.return_value = _FetchResult(
            [
                RawJob(
                    company="RelCo",
                    title="Developer Advocate",
                    url="https://jobs.lever.co/relco/1",
                    source="lever",
                    location_raw="Toronto, Canada",
                )
            ]
        )
        adapters = {"lever": MagicMock(return_value=adapter)}
        result = review_candidate(
            {
                "name": "RelCo",
                "careers_url": "https://jobs.lever.co/relco",
            },
            client=client,
            configured={},
            adapters=adapters,
            probe=True,
        )
        self.assertEqual(result["canada_track_matched"], 0)
        self.assertFalse(result["recommend_enable"])
        self.assertEqual(result["status"], "ok")


class RunReviewTests(unittest.TestCase):
    def test_writes_review_file_and_leaves_companies_yaml_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            seed = tmp_path / "seed.yaml"
            out = tmp_path / "company_candidates.yaml"
            companies_yaml = tmp_path / "companies.yaml"
            companies_yaml.write_text("companies: []\n", encoding="utf-8")
            before = companies_yaml.read_text(encoding="utf-8")
            seed.write_text(
                yaml.safe_dump(
                    {
                        "candidates": [
                            {
                                "name": "ProbeCo",
                                "careers_url": "https://jobs.lever.co/probeco",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            adapter = MagicMock()
            adapter.fetch_company.return_value = _FetchResult(
                [
                    RawJob(
                        company="ProbeCo",
                        title="Backend Engineer",
                        url="https://jobs.lever.co/probeco/1",
                        source="lever",
                        location_raw="Montreal, QC, Canada",
                    )
                ]
            )
            adapters = {"lever": MagicMock(return_value=adapter)}
            summary = run_candidate_review(
                load_seed_file(seed),
                out_path=out,
                probe=True,
                client=MagicMock(),
                adapters=adapters,
                configured={},
            )
            self.assertTrue(out.is_file())
            self.assertEqual(summary["reviewed"], 1)
            doc = yaml.safe_load(out.read_text(encoding="utf-8"))
            self.assertIn("Do not auto-enable", doc.get("note", ""))
            self.assertEqual(doc["candidates"][0]["auto_enable"], False)
            self.assertEqual(companies_yaml.read_text(encoding="utf-8"), before)

    def test_cli_main_no_probe(self):
        from scripts.discover_companies import main as cli_main

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            seed = tmp_path / "seed.yaml"
            out = tmp_path / "out.yaml"
            seed.write_text(
                yaml.safe_dump(
                    {
                        "candidates": [
                            {
                                "name": "AshbyCo",
                                "careers_url": "https://jobs.ashbyhq.com/ashbyco",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with patch(
                "jobseek.companies.candidate_review.load_companies",
                return_value=[],
            ):
                code = cli_main(
                    ["--seed", str(seed), "--out", str(out), "--no-probe", "--json"]
                )
            self.assertEqual(code, 0)
            doc = yaml.safe_load(out.read_text(encoding="utf-8"))
            self.assertEqual(doc["candidates"][0]["ats"], "ashby")
            self.assertEqual(doc["candidates"][0]["board_token"], "ashbyco")
            self.assertEqual(doc["candidates"][0]["status"], "detected")
            self.assertEqual(doc["candidates"][0]["auto_enable"], False)


class WriteReviewDocTests(unittest.TestCase):
    def test_write_creates_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "company_candidates.yaml"
            write_review_document(path, [{"name": "X", "auto_enable": False}])
            self.assertTrue(path.is_file())


if __name__ == "__main__":
    unittest.main()
