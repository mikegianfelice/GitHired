"""SQLite schema for jobseek / githired."""

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS raw_responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    request_key TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    status_code INTEGER,
    body TEXT,
    UNIQUE(source, request_key, fetched_at)
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key TEXT NOT NULL UNIQUE,
    ats_provider TEXT,
    ats_job_id TEXT,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    location_raw TEXT,
    url TEXT NOT NULL,
    apply_url TEXT,
    description TEXT,
    description_hash TEXT,
    salary_raw TEXT,
    salary_min REAL,
    salary_max REAL,
    salary_currency TEXT,
    source TEXT NOT NULL,
    posted_date TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    removed_at TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    company_norm TEXT,
    title_norm TEXT
);

CREATE INDEX IF NOT EXISTS idx_jobs_ats ON jobs(ats_provider, ats_job_id);
CREATE INDEX IF NOT EXISTS idx_jobs_url ON jobs(url);
CREATE INDEX IF NOT EXISTS idx_jobs_company_title ON jobs(company_norm, title_norm);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_removed ON jobs(removed_at);
CREATE INDEX IF NOT EXISTS idx_jobs_source_company ON jobs(source, company);
CREATE INDEX IF NOT EXISTS idx_jobs_last_seen ON jobs(last_seen);

CREATE TABLE IF NOT EXISTS job_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    overall REAL NOT NULL,
    scores_json TEXT NOT NULL,
    hard_filter_json TEXT,
    strengths_json TEXT,
    gaps_json TEXT,
    salary_alignment TEXT,
    rejection_reasons_json TEXT,
    evidence_json TEXT,
    model TEXT,
    score_kind TEXT NOT NULL DEFAULT 'deterministic',
    description_hash TEXT,
    scored_at TEXT NOT NULL,
    config_fingerprint TEXT,
    UNIQUE(job_id, description_hash, score_kind)
);

CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    notes TEXT,
    company_norm TEXT,
    role_norm TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(company_norm, role_norm)
);

CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    name_norm TEXT NOT NULL UNIQUE,
    careers_url TEXT,
    ats TEXT,
    board_token TEXT,
    validation_status TEXT NOT NULL DEFAULT 'unvalidated',
    last_success_at TEXT,
    last_error TEXT,
    industry TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    source TEXT NOT NULL DEFAULT 'yaml',
    domain TEXT,
    discovery_source TEXT,
    last_validated_at TEXT,
    last_job_fetch_at TEXT,
    failure_count INTEGER NOT NULL DEFAULT 0,
    validation_evidence_json TEXT,
    excluded INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_companies_ats ON companies(ats, board_token);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    ok INTEGER,
    summary_json TEXT
);

CREATE TABLE IF NOT EXISTS run_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    level TEXT NOT NULL,
    message TEXT NOT NULL,
    details_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS digests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    job_ids_json TEXT NOT NULL,
    emailed INTEGER NOT NULL DEFAULT 0
);
"""

# Migrations for DBs created before score_kind / companies Phase-2 columns existed.
MIGRATIONS = [
    "ALTER TABLE job_scores ADD COLUMN score_kind TEXT NOT NULL DEFAULT 'deterministic'",
]

JOB_COLUMN_MIGRATIONS = [
    ("description_complete", "ALTER TABLE jobs ADD COLUMN description_complete INTEGER NOT NULL DEFAULT 0"),
    ("description_fetched_at", "ALTER TABLE jobs ADD COLUMN description_fetched_at TEXT"),
    # Progressive pipeline: discover (list) → enrich (details) → rank.
    # pending | processing | complete | failed | stale
    ("enrichment_status", "ALTER TABLE jobs ADD COLUMN enrichment_status TEXT NOT NULL DEFAULT 'pending'"),
    ("enrich_lease_owner", "ALTER TABLE jobs ADD COLUMN enrich_lease_owner TEXT"),
    ("enrich_lease_until", "ALTER TABLE jobs ADD COLUMN enrich_lease_until TEXT"),
    ("enrich_attempts", "ALTER TABLE jobs ADD COLUMN enrich_attempts INTEGER NOT NULL DEFAULT 0"),
    ("enrich_last_error", "ALTER TABLE jobs ADD COLUMN enrich_last_error TEXT"),
    ("enrich_priority", "ALTER TABLE jobs ADD COLUMN enrich_priority INTEGER NOT NULL DEFAULT 0"),
    ("enrich_lease_token", "ALTER TABLE jobs ADD COLUMN enrich_lease_token TEXT"),
    ("enrich_next_retry_at", "ALTER TABLE jobs ADD COLUMN enrich_next_retry_at TEXT"),
    ("enrich_priority_fp", "ALTER TABLE jobs ADD COLUMN enrich_priority_fp TEXT"),
    # Optional salary provenance (backwards compatible; adapters may leave NULL).
    ("salary_confidence", "ALTER TABLE jobs ADD COLUMN salary_confidence TEXT"),
    ("salary_period", "ALTER TABLE jobs ADD COLUMN salary_period TEXT"),
    ("salary_source", "ALTER TABLE jobs ADD COLUMN salary_source TEXT"),
    ("salary_interval", "ALTER TABLE jobs ADD COLUMN salary_interval TEXT"),
    # ATS department/team for bare Engineer software-context matching.
    ("department", "ALTER TABLE jobs ADD COLUMN department TEXT"),
]

SCORE_COLUMN_MIGRATIONS = [
    ("config_fingerprint", "ALTER TABLE job_scores ADD COLUMN config_fingerprint TEXT"),
]

COMPANY_COLUMN_MIGRATIONS = [
    ("domain", "ALTER TABLE companies ADD COLUMN domain TEXT"),
    ("discovery_source", "ALTER TABLE companies ADD COLUMN discovery_source TEXT"),
    ("last_validated_at", "ALTER TABLE companies ADD COLUMN last_validated_at TEXT"),
    ("last_job_fetch_at", "ALTER TABLE companies ADD COLUMN last_job_fetch_at TEXT"),
    ("failure_count", "ALTER TABLE companies ADD COLUMN failure_count INTEGER NOT NULL DEFAULT 0"),
    ("validation_evidence_json", "ALTER TABLE companies ADD COLUMN validation_evidence_json TEXT"),
    ("excluded", "ALTER TABLE companies ADD COLUMN excluded INTEGER NOT NULL DEFAULT 0"),
]
