/**
 * Eval-only architecture helpers must not alter production match scores.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test, before } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
  PREDECLARED_HYPERPARAMS,
  calibratedBlend,
  reciprocalRankFusion,
} from "./eval/architectures.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "..");
const bundle = join(root, "test/.cache/eval_match.bundle.mjs");

let matchProfileWithMode;

before(async () => {
  mkdirSync(dirname(bundle), { recursive: true });
  const build = spawnSync(
    "npx",
    ["--yes", "esbuild", "src/match_contextual.ts", "--bundle", "--platform=neutral", "--format=esm", `--outfile=${bundle}`],
    { cwd: root, encoding: "utf8" },
  );
  if (build.status !== 0) throw new Error(build.stderr || build.stdout);
  const mod = await import(pathToFileURL(bundle).href + `?t=${Date.now()}`);
  matchProfileWithMode = mod.matchProfileWithMode;
});

const snapDoc = JSON.parse(
  readFileSync(join(root, "test/fixtures/eval_snapshot_16d8cffe62f809d4.json"), "utf8"),
);
const snapshot = {
  schema_version: 1,
  dataset_id: snapDoc.dataset_id,
  generated_at: snapDoc.generated_at,
  usd_to_cad: snapDoc.usd_to_cad || 1.35,
  jobs: snapDoc.jobs,
  companies: [],
  stats: {},
};

const profile = {
  skills: ["Python", "SQL", "Databricks"],
  years_experience: 5,
  preferred_roles: ["Senior Data Engineer"],
  preferred_locations: ["Canada"],
  work_arrangements: ["remote", "hybrid"],
  seniority: "senior",
  limit: 10,
};

test("production legacy/contextual scores unchanged by importing architectures helpers", () => {
  const leg1 = matchProfileWithMode(snapshot, { ...profile, ranking_mode: "legacy" });
  const leg2 = matchProfileWithMode(snapshot, { ...profile });
  assert.deepEqual(
    leg1.matches.map((m) => [m.id, m.match_score]),
    leg2.matches.map((m) => [m.id, m.match_score]),
  );
  assert.equal(leg1.ranking_mode, "legacy");
  assert.ok(leg1.ranker_version);

  const ctx = matchProfileWithMode(snapshot, { ...profile, ranking_mode: "contextual" });
  assert.equal(ctx.ranking_mode, "contextual");
  assert.ok(ctx.ranker_version.startsWith("githired.match.contextual"));

  // Fusion returns a different ranking_mode tag and must not mutate inputs.
  const legCopy = structuredClone(leg1.matches);
  const ctxCopy = structuredClone(ctx.matches);
  const blended = calibratedBlend(leg1.matches, ctx.matches, PREDECLARED_HYPERPARAMS.blend_legacy_weight, 10);
  const rrf = reciprocalRankFusion(leg1.matches, ctx.matches, PREDECLARED_HYPERPARAMS.rrf_k, 10);
  assert.equal(blended[0].ranking_mode, "eval_calibrated_blend");
  assert.equal(rrf[0].ranking_mode, "eval_rrf");
  assert.deepEqual(leg1.matches.map((m) => m.match_score), legCopy.map((m) => m.match_score));
  assert.deepEqual(ctx.matches.map((m) => m.match_score), ctxCopy.map((m) => m.match_score));
});
