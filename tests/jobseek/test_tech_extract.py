"""Regression tests for deterministic technology extraction."""

from __future__ import annotations

import unittest

from jobseek.skills.tech_extract import (
    extract_technologies,
    normalize_skill_label,
    skills_overlap,
)


class ExtractFromDescriptionTests(unittest.TestCase):
    def test_sql_only_in_description(self):
        tech = extract_technologies(
            "Senior Software Engineer",
            "Remote - Canada",
            "You will write complex SQL queries against our warehouse.",
        )
        self.assertIn("SQL", tech)
        self.assertNotIn("Snowflake", tech)

    def test_title_only_still_works(self):
        tech = extract_technologies("Senior Software Engineer (Python)", "Canada", "")
        self.assertIn("Python", tech)

    def test_tsql_maps_to_sql_server_plsql_to_sql(self):
        tech = extract_technologies("", "", "Strong T-SQL and stored procedures.")
        self.assertIn("SQL Server", tech)
        self.assertIn("SQL", extract_technologies("", "", "Experience with PL/SQL packages."))
        self.assertEqual(normalize_skill_label("T-SQL"), "SQL Server")
        self.assertEqual(normalize_skill_label("PL/SQL"), "SQL")
        self.assertEqual(normalize_skill_label("MSSQL"), "SQL Server")

    def test_sql_server_postgres_mysql(self):
        tech = extract_technologies(
            "Data Engineer",
            "",
            "SQL Server, PostgreSQL, and MySQL experience required.",
        )
        self.assertIn("SQL Server", tech)
        self.assertIn("PostgreSQL", tech)
        self.assertIn("MySQL", tech)
        # Platform tags must not invent SQL from postgres alone
        snow_only = extract_technologies("", "", "We use Snowflake for analytics.")
        self.assertIn("Snowflake", snow_only)
        self.assertNotIn("SQL", snow_only)
        pg_only = extract_technologies("", "", "Experience with PostgreSQL preferred.")
        self.assertIn("PostgreSQL", pg_only)
        self.assertNotIn("SQL", pg_only)

    def test_multiple_technologies(self):
        tech = extract_technologies(
            "Data Engineer",
            "Remote",
            "Python, PySpark, Databricks, Snowflake, dbt, Airflow, and Kafka on AWS and Azure.",
        )
        for label in (
            "Python",
            "PySpark",
            "Spark",
            "Databricks",
            "Snowflake",
            "dbt",
            "Airflow",
            "Kafka",
            "AWS",
            "Azure",
        ):
            self.assertIn(label, tech)

    def test_case_insensitive(self):
        tech = extract_technologies("", "", "PYTHON and sql and DaTaBrIcKs and SNOWFLAKE")
        self.assertIn("Python", tech)
        self.assertIn("SQL", tech)
        self.assertIn("Databricks", tech)
        self.assertIn("Snowflake", tech)

    def test_missing_description_honest(self):
        self.assertEqual(extract_technologies("Manager", "Toronto", None), [])
        self.assertEqual(extract_technologies("", "", ""), [])

    def test_html_stripped(self):
        tech = extract_technologies(
            "",
            "",
            "<p>Experience with <b>SQL</b> and <em>Python</em></p>",
        )
        self.assertIn("SQL", tech)
        self.assertIn("Python", tech)

    def test_negated_requirements_skipped(self):
        tech = extract_technologies(
            "Backend Engineer",
            "",
            "No SQL experience required. We do not require Kubernetes. Python is essential.",
        )
        self.assertIn("Python", tech)
        self.assertNotIn("SQL", tech)
        self.assertNotIn("Kubernetes", tech)

    def test_sql_is_not_required(self):
        tech = extract_technologies("", "", "SQL is not required for this role. Use our GUI.")
        self.assertNotIn("SQL", tech)

    def test_snowflake_does_not_imply_sql(self):
        tech = extract_technologies(
            "Analytics Engineer",
            "",
            "Our Tech Stack: Snowflake, dbt, Looker.",
        )
        self.assertIn("Snowflake", tech)
        self.assertIn("dbt", tech)
        self.assertNotIn("SQL", tech)

    def test_databricks_does_not_imply_spark_or_sql(self):
        tech = extract_technologies("", "", "Familiarity with Databricks processing.")
        self.assertEqual(tech, ["Databricks"])

    def test_no_fabricated_matches(self):
        tech = extract_technologies(
            "Product Manager",
            "Remote - Canada",
            "Lead cross-functional teams. Stakeholder management. Roadmaps and prioritization.",
        )
        self.assertEqual(tech, [])

    def test_not_just_is_not_negation(self):
        tech = extract_technologies(
            "",
            "",
            "Hands-on experience applying LLMs — not just prototypes. "
            "Strong proficiency in Python and JavaScript/Node.js.",
        )
        self.assertIn("Python", tech)
        self.assertIn("JavaScript", tech)

    def test_new_priority_skills(self):
        tech = extract_technologies(
            "Platform Engineer",
            "",
            "Terraform, Kubernetes (K8s), Redis, Control-M, Helm, Grafana, "
            "GitHub Actions, ClickHouse, and CI/CD pipelines.",
        )
        for label in (
            "Terraform",
            "Kubernetes",
            "Redis",
            "Control-M",
            "Helm",
            "Grafana",
            "GitHub Actions",
            "ClickHouse",
            "CI/CD",
        ):
            self.assertIn(label, tech)

    def test_mcp_requires_ai_context(self):
        self.assertNotIn(
            "MCP",
            extract_technologies("", "", "File transfer uses the MCP protocol for media."),
        )
        self.assertIn(
            "MCP",
            extract_technologies(
                "",
                "",
                "Build AI agents with MCP (Model Context Protocol) tool servers.",
            ),
        )

    def test_placeholder_contamination_ignored(self):
        tech = extract_technologies(
            "",
            "",
            "Requirements: Python. [INSERT RECRUITER NOTE ABOUT Kubernetes HERE]",
        )
        self.assertIn("Python", tech)
        self.assertNotIn("Kubernetes", tech)

    def test_k8s_alias(self):
        self.assertEqual(normalize_skill_label("K8s"), "Kubernetes")
        self.assertIn("Kubernetes", extract_technologies("", "", "Experience with K8s required."))

    def test_cpp_csharp_dotnet_boundaries(self):
        self.assertIn("C++", extract_technologies("", "", "Experience with C++, Python, and Rust."))
        self.assertIn("C++", extract_technologies("", "", "We use C++17 in production."))
        self.assertIn("C#", extract_technologies("", "", "Familiar with (C#) and Java."))
        net = extract_technologies("", "", "Build services on .NET Core and ASP.NET.")
        self.assertIn(".NET", net)
        self.assertNotIn("C#", net)
        self.assertEqual(normalize_skill_label("dotnet"), ".NET")
        self.assertEqual(normalize_skill_label("cpp"), "C++")
        self.assertEqual(normalize_skill_label("csharp"), "C#")

    def test_spark_swift_go_context_aware(self):
        self.assertNotIn("Spark", extract_technologies("", "", "We spark innovation across teams."))
        self.assertIn(
            "Spark",
            extract_technologies("", "", "Experience with Apache Spark and Kafka."),
        )
        self.assertIn(
            "Spark",
            extract_technologies("", "", "Familiarity with Spark, Kafka, and Airflow."),
        )
        self.assertNotIn(
            "Swift",
            extract_technologies("", "", "Deliver a swift and secure experience."),
        )
        self.assertIn(
            "Swift",
            extract_technologies("", "", "Build iOS apps with Swift and SwiftUI."),
        )
        self.assertNotIn(
            "Go",
            extract_technologies("", "", "Own go-to-market strategy with sales."),
        )
        self.assertIn("Go", extract_technologies("", "", "Python or Go experience required."))
        self.assertIn("Go", extract_technologies("", "", "Go programming language preferred."))

    def test_alias_gaps_ml_llm_js_cicd_aws_services(self):
        self.assertEqual(normalize_skill_label("ML"), "Machine Learning")
        self.assertEqual(normalize_skill_label("LLMs"), "LLM")
        self.assertEqual(normalize_skill_label("JS"), "JavaScript")
        self.assertEqual(normalize_skill_label("TS"), "TypeScript")
        self.assertIn(
            "Machine Learning",
            extract_technologies("", "", "Strong ML background required."),
        )
        self.assertIn("LLM", extract_technologies("", "", "Hands-on with LLMs and RAG."))
        self.assertIn(
            "CI/CD",
            extract_technologies(
                "",
                "",
                "Experience with continuous integration and continuous delivery.",
            ),
        )
        self.assertIn("S3", extract_technologies("", "", "Store artifacts in S3 buckets."))
        self.assertIn(
            "AWS Lambda",
            extract_technologies("", "", "Invoke Lambda functions on event triggers."),
        )
        self.assertIn(
            "ECS",
            extract_technologies("", "", "Deploy containers on ECS with Fargate."),
        )

    def test_practice_category_skills_present(self):
        from jobseek.skills.tech_extract import skill_category

        tech = extract_technologies(
            "",
            "",
            "Observability, distributed systems, microservices, agile delivery, "
            "system design, and git workflows. Infrastructure as Code preferred.",
        )
        for label in (
            "Observability",
            "Distributed systems",
            "Microservices",
            "Agile",
            "System design",
            "Git",
            "Infrastructure as Code",
        ):
            self.assertIn(label, tech)
            self.assertEqual(skill_category(label), "practice")


class OverlapTests(unittest.TestCase):
    def test_sql_does_not_exact_match_postgresql_job(self):
        matched, unconfirmed = skills_overlap(["SQL", "Rust"], ["PostgreSQL", "Python"])
        self.assertNotIn("SQL", matched)
        self.assertIn("SQL", unconfirmed)
        self.assertIn("Rust", unconfirmed)

    def test_postgresql_profile_matches_sql_job(self):
        matched, unconfirmed = skills_overlap(["PostgreSQL"], ["SQL", "Python"])
        self.assertIn("PostgreSQL", matched)
        self.assertEqual(unconfirmed, [])

    def test_unconfirmed_is_not_a_gap_claim(self):
        matched, unconfirmed = skills_overlap(["Kafka"], ["Python"])
        self.assertEqual(matched, [])
        self.assertEqual(unconfirmed, ["Kafka"])

    def test_normalization(self):
        matched, _ = skills_overlap(["t-sql", "node.js"], ["SQL", "Node"])
        self.assertIn("SQL Server", matched)  # T-SQL → SQL Server; related to SQL
        self.assertIn("Node", matched)


class PublicExportIntegrationTests(unittest.TestCase):
    def test_select_public_jobs_reads_description(self):
        from datetime import datetime, timezone

        from jobseek.public_shortlist.export import select_public_jobs

        now = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)
        jobs = select_public_jobs(
            [
                {
                    "title": "Senior Software Engineer",
                    "company": "ExampleCo",
                    "location_raw": "Remote - Canada",
                    "description": (
                        "Remote in Canada. You have hands-on experience with complex "
                        "SQL queries and production Python. Databricks a plus."
                        + (" x" * 40)
                    ),
                    "description_complete": 1,
                    "url": "https://boards.greenhouse.io/exampleco/jobs/12345",
                    "apply_url": "https://boards.greenhouse.io/exampleco/jobs/12345",
                    "source": "greenhouse",
                    "ats_provider": "greenhouse",
                    "first_seen": "2026-11-04T08:00:00Z",
                    "last_seen": "2026-11-04T10:00:00Z",
                    "salary_min": 150000,
                    "salary_max": 180000,
                    "salary_currency": "CAD",
                    "removed_at": None,
                }
            ],
            limit=10,
            now=now,
        )
        self.assertEqual(len(jobs), 1)
        self.assertIn("SQL", jobs[0].technologies)
        self.assertIn("Python", jobs[0].technologies)
        self.assertIn("Databricks", jobs[0].technologies)


if __name__ == "__main__":
    unittest.main()
