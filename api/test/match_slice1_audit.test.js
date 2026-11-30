/**
 * Slice-1 audit regressions frozen from dataset 16d8cffe62f809d4.
 * Run: npm test (from api/)
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test, before } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "..");
const matchBundle = join(root, "test/.cache/match_slice1.bundle.mjs");
const fixturePath = join(__dirname, "fixtures/match_slice1_audit_persona.json");

let matchProfile;
let roleFamilyScore;
let locationAllowed;

before(async () => {
  mkdirSync(dirname(matchBundle), { recursive: true });
  const buildMatch = spawnSync(
    "npx",
    [
      "--yes",
      "esbuild",
      "src/match.ts",
      "--bundle",
      "--platform=neutral",
      "--format=esm",
      `--outfile=${matchBundle}`,
    ],
    { cwd: root, encoding: "utf8" },
  );
  if (buildMatch.status !== 0) {
    throw new Error(`esbuild match failed: ${buildMatch.stderr || buildMatch.stdout}`);
  }
  const mod = await import(pathToFileURL(matchBundle).href + `?t=${Date.now()}`);
  matchProfile = mod.matchProfile;
  roleFamilyScore = mod.roleFamilyScore;
  locationAllowed = mod.locationAllowed;
});

const fixture = JSON.parse(readFileSync(fixturePath, "utf8"));

function snapshotFromFixture() {
  return {
    schema_version: fixture.schema_version || 1,
    dataset_id: fixture.dataset_id,
    generated_at: fixture.generated_at,
    usd_to_cad: fixture.usd_to_cad || 1.35,
    jobs: fixture.jobs,
    companies: [],
    stats: {},
  };
}

test("fixture is frozen from audit dataset 16d8cffe62f809d4", () => {
  assert.equal(fixture.dataset_id, "16d8cffe62f809d4");
  const ids = new Set(fixture.jobs.map((j) => j.id));
  for (const id of [
    "8079c6159885513d",
    "794c97359b7a3751",
    "99a4e275af239ea4",
    "bf16c03fb8d3a661",
    "bab13bf9886ee9d5",
    "e37e4855134c95e8",
    "934daed08a238442",
    "9a364d8fef5972a0",
  ]) {
    assert.ok(ids.has(id), `missing ${id}`);
  }
});

test("Ontario profile excludes Hopper QC province-remote twins", () => {
  const qcTravel = fixture.jobs.find((j) => j.id === "8079c6159885513d");
  const qcTrust = fixture.jobs.find((j) => j.id === "794c97359b7a3751");
  const loopio = fixture.jobs.find((j) => j.id === "9a364d8fef5972a0");
  const prefs = fixture.persona.preferred_locations.map((p) => p.toLowerCase());
  assert.equal(qcTravel.province, "QC");
  assert.equal(qcTravel.remote_scope, "province");
  assert.equal(locationAllowed(qcTravel, prefs, ["remote", "hybrid"]), false);
  assert.equal(locationAllowed(qcTrust, prefs, ["remote", "hybrid"]), false);
  assert.equal(locationAllowed(loopio, prefs, ["remote", "hybrid"]), true);

  const result = matchProfile(snapshotFromFixture(), fixture.persona);
  const ids = result.matches.map((m) => m.id);
  assert.ok(!ids.includes("8079c6159885513d"), ids);
  assert.ok(!ids.includes("794c97359b7a3751"), ids);
  assert.ok(ids.includes("9a364d8fef5972a0"), `Loopio ON province-remote should remain: ${ids}`);
});

test("Wrapbook Applied AI ranks above Tempo AI/ML and Affirm MLE II", () => {
  const result = matchProfile(snapshotFromFixture(), fixture.persona);
  const byId = Object.fromEntries(result.matches.map((m) => [m.id, m]));
  // Score each alone if diversity truncated — compare match_score from full eligible set.
  const alone = (id) =>
    matchProfile(
      { ...snapshotFromFixture(), jobs: fixture.jobs.filter((j) => j.id === id) },
      { ...fixture.persona, limit: 1 },
    ).matches[0];
  const wrap = alone("99a4e275af239ea4");
  const tempo = alone("bf16c03fb8d3a661");
  const affirm = alone("bab13bf9886ee9d5");
  assert.ok(wrap, "Wrapbook must remain eligible");
  assert.ok(tempo, "Tempo must remain eligible for pairwise compare");
  assert.ok(affirm, "Affirm MLE must remain eligible for pairwise compare");
  assert.ok(
    wrap.match_score > tempo.match_score,
    `Wrapbook ${wrap.match_score} vs Tempo ${tempo.match_score}`,
  );
  assert.ok(
    wrap.match_score > affirm.match_score,
    `Wrapbook ${wrap.match_score} vs Affirm ${affirm.match_score}`,
  );
  // Returned ranking (when all present) should also prefer Wrapbook over those two.
  if (byId["99a4e275af239ea4"] && byId["bf16c03fb8d3a661"]) {
    assert.ok(
      result.matches.findIndex((m) => m.id === "99a4e275af239ea4") <
        result.matches.findIndex((m) => m.id === "bf16c03fb8d3a661"),
    );
  }
});

test("Opslevel Platform Engineer does not clear Data Platform preferred-role gate", () => {
  assert.ok(roleFamilyScore("Platform Engineer", "Data Platform Engineer") < 0.6);
  const ops = fixture.jobs.find((j) => j.id === "e37e4855134c95e8");
  assert.equal(ops.title, "Platform Engineer");
  const alone = matchProfile(
    { ...snapshotFromFixture(), jobs: [ops] },
    { ...fixture.persona, limit: 1 },
  );
  assert.equal(alone.matches.length, 0, "Opslevel must be ineligible under audit persona roles");
  const result = matchProfile(snapshotFromFixture(), fixture.persona);
  assert.ok(!result.matches.some((m) => m.id === "e37e4855134c95e8"));
});

test("Clutch DE gaps do not list leftover profile skills as job requirements", () => {
  const clutch = fixture.jobs.find((j) => j.id === "934daed08a238442");
  const alone = matchProfile(
    { ...snapshotFromFixture(), jobs: [clutch] },
    { ...fixture.persona, limit: 1 },
  );
  assert.equal(alone.matches.length, 1);
  const gapsText = (alone.matches[0].gaps || []).join(" ").toLowerCase();
  assert.ok(!/databricks/.test(gapsText), gapsText);
  assert.ok(!/\brag\b/.test(gapsText), gapsText);
  assert.ok(!/\bmcp\b/.test(gapsText), gapsText);
  assert.ok(!/agent orchestration/.test(gapsText), gapsText);
  assert.ok(!/stakeholder management/.test(gapsText), gapsText);
  assert.ok(!/skills not mentioned/.test(gapsText), gapsText);
  assert.ok(alone.matches[0].match_score <= 90, `overconfident score ${alone.matches[0].match_score}`);
});
