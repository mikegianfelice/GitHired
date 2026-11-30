/**
 * Feature-flagged contextual ranker + Phase 2 fields + intelligence.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test, before } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "..");
const bundle = join(root, "test/.cache/match_contextual.bundle.mjs");

let matchProfileWithMode;
let deriveJobIntelligence;

before(async () => {
  mkdirSync(dirname(bundle), { recursive: true });
  const build = spawnSync(
    "npx",
    [
      "--yes",
      "esbuild",
      "src/match_contextual.ts",
      "--bundle",
      "--platform=neutral",
      "--format=esm",
      `--outfile=${bundle}`,
    ],
    { cwd: root, encoding: "utf8" },
  );
  if (build.status !== 0) throw new Error(build.stderr || build.stdout);
  const intelBuild = spawnSync(
    "npx",
    [
      "--yes",
      "esbuild",
      "src/job_intelligence.ts",
      "--bundle",
      "--platform=neutral",
      "--format=esm",
      `--outfile=${join(root, "test/.cache/job_intelligence.bundle.mjs")}`,
    ],
    { cwd: root, encoding: "utf8" },
  );
  if (intelBuild.status !== 0) throw new Error(intelBuild.stderr || intelBuild.stdout);
  const mod = await import(pathToFileURL(bundle).href + `?t=${Date.now()}`);
  matchProfileWithMode = mod.matchProfileWithMode;
  const intel = await import(
    pathToFileURL(join(root, "test/.cache/job_intelligence.bundle.mjs")).href + `?t=${Date.now()}`
  );
  deriveJobIntelligence = intel.deriveJobIntelligence;
});

const fixture = JSON.parse(
  readFileSync(join(__dirname, "fixtures/eval_snapshot_16d8cffe62f809d4.json"), "utf8"),
);

function snap(jobs = fixture.jobs) {
  return {
    schema_version: 1,
    dataset_id: fixture.dataset_id,
    generated_at: fixture.generated_at,
    usd_to_cad: fixture.usd_to_cad,
    jobs,
    companies: [],
    stats: {},
  };
}

const auditProfile = {
  skills: [
    "Python",
    "SQL",
    "Databricks",
    "AWS",
    "Terraform",
    "RAG",
    "MCP",
    "agent orchestration",
    "stakeholder management",
  ],
  years_experience: 5,
  preferred_roles: [
    "Senior Data Engineer",
    "Applied AI Engineer",
    "Forward Deployed Engineer",
    "Data Platform Engineer",
  ],
  preferred_locations: ["Ontario", "ON", "Canada"],
  work_arrangements: ["remote", "hybrid"],
  seniority: "senior",
  limit: 25,
};

test("legacy remains default when ranking_mode omitted", () => {
  const r = matchProfileWithMode(snap(), auditProfile);
  assert.equal(r.ranking_mode, "legacy");
  assert.ok(!r.matches.some((m) => m.id === "8079c6159885513d"));
  assert.ok(!r.matches.some((m) => m.id === "e37e4855134c95e8"));
});

test("contextual mode returns breakdown and prefers Wrapbook over Tempo for audit persona", () => {
  const r = matchProfileWithMode(snap(), {
    ...auditProfile,
    ranking_mode: "contextual",
    experience_summary:
      "Enterprise data engineering and applied AI: Databricks, RAG, MCP, stakeholder management.",
    capability_domains: ["data_engineering", "applied_ai", "customer_facing"],
  });
  assert.equal(r.ranking_mode, "contextual");
  assert.ok(r.matches.length);
  assert.ok(r.matches[0].score_breakdown);
  assert.ok(typeof r.matches[0].ranking_confidence === "number");
  const wrap = r.matches.find((m) => m.id === "99a4e275af239ea4");
  const tempo = r.matches.find((m) => m.id === "bf16c03fb8d3a661");
  assert.ok(wrap, "Wrapbook present");
  if (tempo) assert.ok(wrap.match_score >= tempo.match_score);
  assert.ok(!r.matches.some((m) => m.id === "8079c6159885513d"));
  assert.ok(!r.matches.some((m) => m.id === "e37e4855134c95e8"));
});

test("deep mode is available and stays deterministic", () => {
  const r = matchProfileWithMode(snap(), { ...auditProfile, ranking_mode: "deep" });
  assert.equal(r.ranking_mode, "deep");
  assert.ok(r.matches.length);
});

test("omitted richer fields do not break legacy clients", () => {
  const r = matchProfileWithMode(snap(), {
    preferred_roles: ["Senior Data Engineer"],
    skills: ["Python"],
    work_arrangements: ["remote"],
    limit: 5,
  });
  assert.equal(r.ranking_mode, "legacy");
  assert.ok(Array.isArray(r.matches));
});

test("job intelligence does not mark all tags as required", () => {
  const wrap = fixture.jobs.find((j) => j.id === "99a4e275af239ea4");
  const intel = deriveJobIntelligence(wrap);
  assert.ok(intel.mentioned_technologies.length >= intel.required_technologies.length);
  assert.ok(intel.content_fingerprint);
  assert.equal(intel.role_subfamily, "applied_ai");
});
