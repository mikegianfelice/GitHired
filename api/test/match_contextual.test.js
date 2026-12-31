/**
 * Feature-flagged contextual ranker + Phase 2 fields + intelligence + explanation checks.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync, unlinkSync } from "node:fs";
import { dirname, join } from "node:path";
import { test, before } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "..");
const bundle = join(root, "test/.cache/match_contextual.bundle.mjs");
const intelBundle = join(root, "test/.cache/job_intelligence.bundle.mjs");
const ontoBundle = join(root, "test/.cache/capability_ontology.bundle.mjs");

let matchProfileWithMode;
let RANKER_VERSIONS;
let formatJdRespCitation;
let isCompleteJdSentence;
let deriveJobIntelligence;
let transferSupport;
let isCultureOrBoilerplate;
let responsibilitySnippets;
let roleFocusedText;

before(async () => {
  mkdirSync(dirname(bundle), { recursive: true });
  for (const [entry, out] of [
    ["src/match_contextual.ts", bundle],
    ["src/job_intelligence.ts", intelBundle],
    ["src/capability_ontology.ts", ontoBundle],
  ]) {
    const build = spawnSync(
      "npx",
      ["--yes", "esbuild", entry, "--bundle", "--platform=neutral", "--format=esm", `--outfile=${out}`],
      { cwd: root, encoding: "utf8" },
    );
    if (build.status !== 0) throw new Error(build.stderr || build.stdout);
  }
  const mod = await import(pathToFileURL(bundle).href + `?t=${Date.now()}`);
  matchProfileWithMode = mod.matchProfileWithMode;
  RANKER_VERSIONS = mod.RANKER_VERSIONS;
  formatJdRespCitation = mod.formatJdRespCitation;
  isCompleteJdSentence = mod.isCompleteJdSentence;
  const intel = await import(pathToFileURL(intelBundle).href + `?t=${Date.now()}`);
  deriveJobIntelligence = intel.deriveJobIntelligence;
  isCultureOrBoilerplate = intel.isCultureOrBoilerplate;
  responsibilitySnippets = intel.responsibilitySnippets;
  roleFocusedText = intel.roleFocusedText;
  const onto = await import(pathToFileURL(ontoBundle).href + `?t=${Date.now()}`);
  transferSupport = onto.transferSupport;
});

const fixture = JSON.parse(
  readFileSync(join(__dirname, "fixtures/eval_snapshot_16d8cffe62f809d4.json"), "utf8"),
);
// Ranking evals pin to the b47b699 547-job holdout. Production
// api/data/jobs.snapshot.json remains the live dataset and must not be the
// source of expected order for these tests.
const FROZEN_547_PATH = join(__dirname, "fixtures/jobs_snapshot_547_b47b699.json");
const liveSnap = JSON.parse(readFileSync(FROZEN_547_PATH, "utf8"));
const productionSnapPath = join(root, "data/jobs.snapshot.json");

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

function liveJob(id) {
  return liveSnap.jobs.find((j) => j.id === id);
}

test("eval holdout is frozen 547-job fixture; production match modules stay under test", () => {
  assert.equal(liveSnap.jobs.length, 547);
  assert.equal(liveSnap.dataset_id, "16d8cffe62f809d4");
  assert.equal(liveSnap.generated_at, "2026-11-29T21:16:23Z");
  // Production ranking entrypoints are what before() bundled — not a vendored eval copy.
  const prodContextual = readFileSync(join(root, "src/match_contextual.ts"), "utf8");
  const prodMatch = readFileSync(join(root, "src/match.ts"), "utf8");
  assert.ok(prodContextual.includes("export function matchProfileWithMode"));
  assert.ok(prodMatch.includes("export function matchProfile"));
  assert.ok(typeof matchProfileWithMode === "function");
  assert.ok(RANKER_VERSIONS.legacy);
  // Live dataset path remains distinct from the frozen holdout file.
  const prod = JSON.parse(readFileSync(productionSnapPath, "utf8"));
  assert.ok(Array.isArray(prod.jobs));
  assert.ok(prod.jobs.length >= 200);
});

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
  limit: 15,
  experience_summary:
    "Enterprise data engineering and applied AI: Databricks, RAG, MCP, stakeholder management.",
  capability_domains: ["data_engineering", "applied_ai", "customer_facing"],
};

test("legacy remains default when ranking_mode omitted", () => {
  const r = matchProfileWithMode(snap(), auditProfile);
  assert.equal(r.ranking_mode, "legacy");
  assert.equal(r.ranker_version, RANKER_VERSIONS.legacy);
});

test("omitted ranking_mode equals explicit legacy (same ids and scores)", () => {
  const base = {
    skills: ["Python", "SQL", "Databricks"],
    years_experience: 5,
    preferred_roles: ["Senior Data Engineer", "Data Platform Engineer"],
    preferred_locations: ["Ontario", "Canada"],
    work_arrangements: ["remote", "hybrid"],
    seniority: "senior",
    limit: 10,
  };
  const omitted = matchProfileWithMode(snap(liveSnap.jobs), base);
  const explicit = matchProfileWithMode(snap(liveSnap.jobs), { ...base, ranking_mode: "legacy" });
  assert.equal(omitted.ranking_mode, "legacy");
  assert.equal(explicit.ranking_mode, "legacy");
  assert.equal(omitted.ranker_version, RANKER_VERSIONS.legacy);
  assert.equal(explicit.ranker_version, RANKER_VERSIONS.legacy);
  assert.deepEqual(
    omitted.matches.map((m) => [m.id, m.match_score]),
    explicit.matches.map((m) => [m.id, m.match_score]),
  );
});

test("old-style match payload (no ranking_mode, no Phase 2) still works with ranker metadata", () => {
  const r = matchProfileWithMode(snap(liveSnap.jobs), {
    skills: ["Python", "SQL", "AWS"],
    years_experience: 5,
    preferred_roles: ["Senior Data Engineer"],
    preferred_locations: ["Canada"],
    work_arrangements: ["remote", "hybrid"],
    seniority: "senior",
    limit: 5,
  });
  assert.equal(r.ranking_mode, "legacy");
  assert.equal(r.ranker_version, "githired.match.legacy.v1");
  assert.ok(Array.isArray(r.matches));
  assert.ok(r.matches.length >= 1);
  for (const m of r.matches) {
    assert.ok(typeof m.match_score === "number");
    assert.ok(m.id);
  }
});

test("every ranking_mode returns ranking_mode and stable ranker_version", () => {
  const base = {
    skills: ["Python", "RAG"],
    preferred_roles: ["Applied AI Engineer", "Forward Deployed Engineer"],
    preferred_locations: ["Canada"],
    work_arrangements: ["remote"],
    seniority: "senior",
    limit: 3,
  };
  const expected = {
    legacy: RANKER_VERSIONS.legacy,
    contextual: RANKER_VERSIONS.contextual,
    fast: RANKER_VERSIONS.fast,
    deep: RANKER_VERSIONS.deep,
  };
  for (const [mode, version] of Object.entries(expected)) {
    const r = matchProfileWithMode(snap(), { ...base, ranking_mode: mode });
    assert.equal(r.ranking_mode, mode, mode);
    assert.equal(r.ranker_version, version, mode);
    assert.match(r.ranker_version, /^githired\.match\./);
    assert.ok(!/^[0-9a-f]{7,40}$/i.test(r.ranker_version), "not a floating git SHA");
  }
});

test("culture boilerplate does not create applied_ai or forward_deployed themes", () => {
  const cases = [
    ["dd62138343a1edab", "Affirm Cost Engineering"],
    ["1c5d2c8f0baa2f67", "Render Analytics"],
    ["ab0278ceab053dd2", "ClickHouse Product Metrics"],
  ];
  for (const [id, label] of cases) {
    const j = liveJob(id);
    assert.ok(j, label);
    const intel = deriveJobIntelligence(j);
    assert.ok(!intel.responsibility_themes.includes("applied_ai"), `${label} applied_ai`);
    assert.ok(!intel.responsibility_themes.includes("forward_deployed"), `${label} fde`);
  }
  assert.ok(
    isCultureOrBoilerplate("Whether you're building LLM-powered applications, scalable SaaS products"),
  );
  assert.ok(isCultureOrBoilerplate("We attract and retain people who are naturally curious, have grit"));
});

test("Opslevel ABOUT product marketing must not theme applied_ai or clear Data Platform gate", () => {
  const ops = liveJob("e37e4855134c95e8");
  assert.ok(ops);
  assert.ok(/ABOUT OPSLEVEL/i.test(ops.description_excerpt || ""));
  const intel = deriveJobIntelligence(ops);
  assert.ok(!intel.responsibility_themes.includes("applied_ai"), `themes=${intel.responsibility_themes}`);
  assert.ok(intel.responsibility_themes.includes("platform") || intel.role_family === "platform_engineering");
  assert.equal(intel.responsibilities.length, 0);
  const r = matchProfileWithMode(snap(liveSnap.jobs), {
    ...auditProfile,
    ranking_mode: "contextual",
    limit: 25,
  });
  assert.ok(!r.matches.some((m) => m.id === "e37e4855134c95e8"), "Opslevel must not rank for audit persona");
});

test("jd_resp rejects hiring pitch and team-composition lines", () => {
  const q = liveJob("0f8552aec3dbfa77");
  const intelQ = deriveJobIntelligence(q);
  assert.ok(!intelQ.responsibilities.some((s) => /career inflection/i.test(s)));
  assert.equal(intelQ.responsibilities.length, 0);

  const loop = liveJob("f70ef06da8f32f53");
  const snippets = responsibilitySnippets(loop.description_excerpt, loop.title);
  assert.ok(!snippets.some((s) => /you.?ll join a team of/i.test(s)));
  const intelL = deriveJobIntelligence(loop);
  // Role text has AI engineering / LLM-based systems — theme OK; citation must not be team-join.
  assert.ok(intelL.responsibility_themes.includes("applied_ai"));
  assert.ok(
    intelL.responsibilities.some((s) => /LLM-based systems|AI engineering|AI-powered features/i.test(s)),
  );
  assert.ok(!intelL.responsibilities.some((s) => /join a team of Engineers, ML practitioners/i.test(s)));
});

test("Affirm Online Storage does not get data_engineering from storage/backend org blurb", () => {
  const j = liveJob("478401575815834d");
  assert.ok(j);
  const intel = deriveJobIntelligence(j);
  assert.ok(!intel.responsibility_themes.includes("data_engineering"), `themes=${intel.responsibility_themes}`);
});

test("Engineering Manager does not outrank IC DEs for senior IC profile", () => {
  const r = matchProfileWithMode(snap(liveSnap.jobs), {
    ...auditProfile,
    ranking_mode: "contextual",
    limit: 20,
  });
  const em = r.matches.find((m) => /engineering manager/i.test(m.title));
  const de = r.matches.find((m) => /data engineer/i.test(m.title) && !/manager/i.test(m.title));
  assert.ok(de, "expected an IC DE in results");
  if (em) {
    assert.ok(em.match_score < de.match_score, `EM ${em.match_score} vs DE ${de.match_score}`);
    assert.ok((em.evidence?.negative || []).includes("people_manager_vs_ic"));
  }
});

test("FDE-only persona ranks actual FDE titles above Wrapbook/RAVL", () => {
  const r = matchProfileWithMode(snap(liveSnap.jobs), {
    skills: ["Python", "AWS", "RAG", "customer facing", "stakeholder management"],
    years_experience: 5,
    preferred_roles: ["Forward Deployed Engineer"],
    preferred_locations: ["ON", "Canada"],
    work_arrangements: ["remote", "hybrid"],
    seniority: "senior",
    limit: 15,
    ranking_mode: "contextual",
  });
  const top = r.matches.slice(0, 5);
  assert.ok(top.some((m) => /forward deployed/i.test(m.title)), top.map((m) => m.title).join("; "));
  const wrapIdx = r.matches.findIndex((m) => m.id === "99a4e275af239ea4");
  const trexoIdx = r.matches.findIndex((m) => /trexo/i.test(m.company) && /forward deployed/i.test(m.title));
  const spellIdx = r.matches.findIndex((m) => /spellbook/i.test(m.company));
  const firstFde = [trexoIdx, spellIdx].filter((i) => i >= 0).sort((a, b) => a - b)[0];
  assert.ok(firstFde != null && firstFde < 5, `FDE idx=${firstFde}`);
  if (wrapIdx >= 0) assert.ok(firstFde < wrapIdx, `Wrapbook@${wrapIdx} vs FDE@${firstFde}`);
});

test("Wrapbook Applied AI keeps role cues after Opportunity header strip", () => {
  const wrap = liveJob("99a4e275af239ea4");
  const focused = roleFocusedText(wrap.description_excerpt, wrap.title);
  assert.ok(/agentic systems|build AI agents/i.test(focused));
  const intel = deriveJobIntelligence(wrap);
  assert.ok(intel.responsibility_themes.includes("applied_ai"));
  assert.ok(intel.responsibilities.some((r) => /build AI agents|Agentic Systems/i.test(r)));
  assert.ok(!intel.responsibilities.some((r) => /^The Opportunity:/i.test(r)));
});

test("jd_resp is never a title header or culture line", () => {
  const wrap = liveJob("99a4e275af239ea4");
  const snippets = responsibilitySnippets(
    "The Opportunity: Senior Software Engineer II, Applied AI (Remote - USA / Canada) We are looking for a Senior Software Engineer II, Applied AI to join our Agentic Systems team, where you'll build AI agents that automate workflows.",
    wrap.title,
  );
  assert.ok(snippets.length);
  assert.ok(!snippets.some((s) => /^The Opportunity:/i.test(s)));
  assert.ok(snippets.some((s) => /build AI agents/i.test(s)));
});

test("mixed audit persona: Wrapbook above Clutch; DEs stay in top 15; no de_without penalty", () => {
  const r = matchProfileWithMode(snap(liveSnap.jobs), {
    ...auditProfile,
    ranking_mode: "contextual",
  });
  assert.equal(r.ranking_mode, "contextual");
  const wrap = r.matches.find((m) => m.id === "99a4e275af239ea4");
  const clutch = r.matches.find((m) => m.id === "934daed08a238442");
  const samsara = r.matches.find((m) => m.id === "4898e8f424cbbd74");
  const questrade = r.matches.find((m) => m.id === "0f8552aec3dbfa77");
  assert.ok(wrap && clutch, "wrap+clutch present");
  assert.ok(wrap.match_score >= clutch.match_score);
  assert.ok(
    (wrap.score_breakdown?.responsibility || 0) > (clutch.score_breakdown?.responsibility || 0),
  );
  assert.ok(samsara || questrade, "at least one classic DE in top 15");
  for (const m of r.matches) {
    assert.ok(!(m.evidence?.negative || []).includes("de_without_applied_ai_jd"));
  }
  const clutchPos = (clutch.evidence?.positive || []).join(" ");
  assert.ok(!/applied_ai_orientation|theme:applied_ai/.test(clutchPos));
  assert.ok(!/^jd_resp:The Opportunity:/i.test(clutchPos));
});

test("direct confirmed skills do not collapse to ~0.35", () => {
  const clutch = liveJob("934daed08a238442");
  const intel = deriveJobIntelligence(clutch);
  const tech = transferSupport(
    ["python", "sql", "databricks", "aws", "terraform", "rag", "mcp", "agent orchestration", "stakeholder management"],
    intel.scored_technologies,
    intel.mentioned_technologies,
  );
  assert.ok(tech.direct_hits.length >= 3, `hits=${tech.direct_hits}`);
  assert.ok(tech.score >= 0.7, `tech score ${tech.score}`);
});

test("DE-only persona prefers DEs; applied-AI-only prefers Wrapbook over Clutch", () => {
  const deOnly = matchProfileWithMode(snap(liveSnap.jobs), {
    skills: ["Python", "SQL", "Databricks", "AWS", "Terraform"],
    preferred_roles: ["Senior Data Engineer", "Data Platform Engineer"],
    preferred_locations: ["Canada"],
    work_arrangements: ["remote", "hybrid"],
    seniority: "senior",
    limit: 10,
    ranking_mode: "contextual",
    capability_domains: ["data_engineering"],
    experience_summary: "Data engineering with Databricks and Spark",
  });
  assert.ok(deOnly.matches[0].title.match(/data/i));

  const aiOnly = matchProfileWithMode(snap(liveSnap.jobs), {
    skills: ["Python", "RAG", "LLM", "AWS", "MCP"],
    preferred_roles: ["Applied AI Engineer", "Forward Deployed Engineer"],
    preferred_locations: ["Canada"],
    work_arrangements: ["remote", "hybrid"],
    seniority: "senior",
    limit: 10,
    ranking_mode: "contextual",
    capability_domains: ["applied_ai", "customer_facing"],
    experience_summary: "Applied AI agents, RAG, MCP",
  });
  const wrapIdx = aiOnly.matches.findIndex((m) => m.id === "99a4e275af239ea4");
  const clutchIdx = aiOnly.matches.findIndex((m) => m.id === "934daed08a238442");
  assert.ok(wrapIdx >= 0 && wrapIdx < 3);
  if (clutchIdx >= 0) assert.ok(wrapIdx < clutchIdx);
});

test("Phase 2 summary/exclusions change ranking; omitted stays unknown", () => {
  const base = {
    skills: ["Python", "SQL"],
    preferred_roles: ["Senior Data Engineer", "Applied AI Engineer"],
    work_arrangements: ["remote", "hybrid"],
    preferred_locations: ["Canada"],
    seniority: "senior",
    limit: 10,
    ranking_mode: "contextual",
  };
  const without = matchProfileWithMode(snap(), base);
  const withSummary = matchProfileWithMode(snap(), {
    ...base,
    experience_summary: "Applied AI agents, RAG, LangGraph, customer-facing delivery",
    capability_domains: ["applied_ai", "customer_facing"],
  });
  assert.notEqual(
    without.matches.map((m) => m.id).join(","),
    withSummary.matches.map((m) => m.id).join(","),
  );
});

test("deep mode available; legacy clients unaffected by omitted richer fields", () => {
  assert.equal(
    matchProfileWithMode(snap(), { ...auditProfile, ranking_mode: "deep" }).ranking_mode,
    "deep",
  );
  const legacy = matchProfileWithMode(snap(), {
    preferred_roles: ["Senior Data Engineer"],
    skills: ["Python"],
    work_arrangements: ["remote"],
    limit: 5,
  });
  assert.equal(legacy.ranking_mode, "legacy");
});

test("formatJdRespCitation: complete sentences stay jd_resp; mid-word and ellipsis become excerpts", () => {
  const wrapbook =
    "We are looking for a Senior Software Engineer II, Applied AI to join our Agentic Systems team, where you'll build AI agents that automate workflows for teams across Wrapbook.";
  const ravl =
    "As a Principal Data Engineering leader at RAVL, you will design, define, and elevate enterprise-grade data and AI platforms that are secure, scalable, and high-performance.";
  assert.equal(isCompleteJdSentence(wrapbook), true);
  assert.equal(formatJdRespCitation(wrapbook), `jd_resp:${wrapbook}`);
  assert.equal(formatJdRespCitation(ravl), `jd_resp:${ravl}`);

  // ClickHouse-style: under maxLen but ends mid-word — must be excerpt, not jd_resp.
  const clickhouse =
    "We build and maintain the integrations that make ClickHouse accessible to millions of developers, data practitioners, and AI agents worldwide, from high-level data visualization pl";
  assert.equal(isCompleteJdSentence(clickhouse), false);
  assert.equal(clickhouse.length, 180);
  const ch = formatJdRespCitation(clickhouse);
  assert.ok(ch.startsWith("jd_resp_excerpt:"), ch);
  assert.ok(!ch.startsWith("jd_resp:We build"), ch);
  assert.ok(ch.endsWith("…"), ch);
  assert.ok(ch.includes("visualization pl"), ch);

  // Spellbook-style: source already ends in U+2026 — excerpt, do not double ellipsis.
  const spellbook = "In this role, you'll work directly with large law firms and in-house legal teams to…";
  assert.equal(isCompleteJdSentence(spellbook), false);
  const sp = formatJdRespCitation(spellbook);
  assert.equal(sp, `jd_resp_excerpt:${spellbook}`);
  assert.ok(!sp.endsWith("……"), sp);

  // ASCII "..." also counts as existing ellipsis.
  const asciiEllipsis = "You'll partner directly with internal teams to find high-leve...";
  assert.equal(formatJdRespCitation(asciiEllipsis), `jd_resp_excerpt:${asciiEllipsis}`);

  // Over-budget path still prefers a complete leading sentence when one fits.
  const longComplete = `${wrapbook} ${"Word ".repeat(40)} trailing fragment without end`;
  const longFmt = formatJdRespCitation(longComplete, 200);
  assert.ok(longFmt.startsWith("jd_resp:"), longFmt);
  assert.ok(isCompleteJdSentence(longFmt.slice("jd_resp:".length)), longFmt);
});

test("citation formatting does not change scores/order on 547-job snapshot (vs 31d0bfa)", async () => {
  // Empirical before/after without git history (shallow CI checkout is fetch-depth: 1).
  // Fixture is the exact match_contextual.ts from 31d0bfa; copy beside api/src so
  // relative imports resolve, then bundle — no `git show`.
  const fixturePath = join(root, "test/fixtures/match_contextual_31d0bfa.ts");
  const oldSrcPath = join(root, "src/.match_contextual_31d0bfa.ts");
  const oldBundle = join(root, "test/.cache/match_contextual_31d0bfa.bundle.mjs");
  const oldSrc = readFileSync(fixturePath, "utf8");
  assert.ok(oldSrc.includes("formatJdRespCitation"), "missing vendored 31d0bfa fixture");
  assert.ok(
    /if \(trimmed\.length <= maxLen\) \{\s*return `jd_resp:\$\{trimmed\}`;/s.test(oldSrc),
    "fixture must retain 31d0bfa short-path jd_resp behavior",
  );
  mkdirSync(dirname(oldBundle), { recursive: true });
  writeFileSync(oldSrcPath, oldSrc);
  let oldMatch;
  try {
    const buildOld = spawnSync(
      "npx",
      ["--yes", "esbuild", oldSrcPath, "--bundle", "--platform=neutral", "--format=esm", `--outfile=${oldBundle}`],
      { cwd: root, encoding: "utf8" },
    );
    assert.equal(buildOld.status, 0, buildOld.stderr || buildOld.stdout);
    const oldMod = await import(pathToFileURL(oldBundle).href + `?t=${Date.now()}`);
    oldMatch = oldMod.matchProfileWithMode;
  } finally {
    try {
      unlinkSync(oldSrcPath);
    } catch {
      /* ignore */
    }
  }

  assert.equal(liveSnap.jobs.length, 547);

  const statedIc = {
    skills: [
      "Python",
      "SQL",
      "Databricks",
      "AWS",
      "Terraform",
      "RAG",
      "MCP",
      "LLM",
      "LangChain",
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
    experience_summary:
      "Hands-on senior IC: Databricks lakehouse, Python/SQL pipelines, AWS/Terraform, RAG/MCP/LLM agent systems. Not seeking people-management roles.",
    career_direction: "Hands-on senior IC applied AI and data platform engineering; not people management.",
    capability_domains: ["data_engineering", "applied_ai", "customer_facing"],
    // Omit exclusions here: legacy now honors them; 31d0bfa fixture did not. Citation
    // identity must use profiles where exclusion behavior is unchanged (empty/omitted).
    hard_requirements: ["Python"],
  };
  const diagnosticEm = {
    skills: statedIc.skills,
    years_experience: 5,
    preferred_roles: [
      "Senior Data Engineer",
      "Applied AI Engineer",
      "Forward Deployed Engineer",
      "Engineering Manager",
    ],
    preferred_locations: ["Ontario", "ON", "Canada"],
    work_arrangements: ["remote", "hybrid"],
    limit: 25,
    experience_summary: "Enterprise data engineering and applied AI: Databricks, RAG, MCP, stakeholder management.",
    capability_domains: ["data_engineering", "applied_ai", "customer_facing"],
    hard_requirements: ["Python"],
  };
  const partial = {
    skills: ["Python", "SQL", "Databricks", "AWS", "Terraform", "RAG", "MCP"],
    years_experience: 5,
    preferred_roles: ["Senior Data Engineer", "Applied AI Engineer"],
    preferred_locations: ["Ontario", "Canada"],
    work_arrangements: ["remote", "hybrid"],
    seniority: "senior",
    limit: 25,
    experience_summary: "Senior data engineer with Databricks and AWS.",
    capability_domains: ["data_engineering", "applied_ai"],
    hard_requirements: ["Python"],
  };

  function scoringFingerprint(result) {
    // ranking_confidence is omitted: exact canonical skill reporting (shared vocabulary
    // aliases) can change confidence without changing match_score or order — holdout
    // NDCG@10 / P@5 is the ship gate for ranking changes.
    return result.matches.map((m) => ({
      id: m.id,
      match_score: m.match_score,
      score_breakdown: m.score_breakdown ?? null,
    }));
  }

  const snapshot = snap(liveSnap.jobs);
  const profiles = [
    ["stated_ic", statedIc],
    ["diagnostic_em", diagnosticEm],
    ["partial", partial],
  ];
  const modes = ["legacy", "contextual", "fast", "deep"];
  for (const [name, profile] of profiles) {
    for (const mode of modes) {
      const input = { ...profile, ranking_mode: mode };
      const before = oldMatch(snapshot, input);
      const after = matchProfileWithMode(snapshot, input);
      assert.deepEqual(
        scoringFingerprint(after),
        scoringFingerprint(before),
        `scores/order diverged for ${name}/${mode}`,
      );
      assert.deepEqual(
        after.matches.map((m) => m.id),
        before.matches.map((m) => m.id),
        `rank order diverged for ${name}/${mode}`,
      );
    }
  }

  // Live citation labels after the fix (display only).
  const ctx = matchProfileWithMode(snapshot, { ...statedIc, ranking_mode: "contextual" });
  const byId = Object.fromEntries(ctx.matches.map((m) => [m.id, m]));
  const citeOf = (id) =>
    (byId[id]?.evidence?.positive || []).find(
      (e) => String(e).startsWith("jd_resp:") || String(e).startsWith("jd_resp_excerpt:"),
    );
  const wrapCite = citeOf("99a4e275af239ea4");
  assert.ok(wrapCite?.startsWith("jd_resp:"), wrapCite);
  assert.ok(isCompleteJdSentence(wrapCite.slice("jd_resp:".length)), wrapCite);

  const click = citeOf("6c7833976aeb7d6a");
  if (click) {
    assert.ok(click.startsWith("jd_resp_excerpt:"), click);
  }
  const spell = citeOf("17c9fd3c7ceb9813");
  if (spell) {
    assert.ok(spell.startsWith("jd_resp_excerpt:"), spell);
    assert.ok(!spell.endsWith("……"), spell);
  }
});

test("fast is score-identical to contextual; result-level ranking_mode is fast", () => {
  const profile = { ...auditProfile, limit: 15 };
  const ctx = matchProfileWithMode(snap(liveSnap.jobs), { ...profile, ranking_mode: "contextual" });
  const fast = matchProfileWithMode(snap(liveSnap.jobs), { ...profile, ranking_mode: "fast" });
  assert.equal(fast.ranking_mode, "fast");
  assert.equal(fast.ranker_version, RANKER_VERSIONS.fast);
  assert.equal(ctx.ranking_mode, "contextual");
  assert.deepEqual(
    fast.matches.map((m) => [m.id, m.match_score, m.score_breakdown]),
    ctx.matches.map((m) => [m.id, m.match_score, m.score_breakdown]),
  );
  assert.ok(fast.matches.every((m) => m.ranking_mode === "fast"));
  assert.ok(ctx.matches.every((m) => m.ranking_mode === "contextual"));
});

test("exclusions are case-insensitive title matches in legacy and contextual", () => {
  const snapshot = snap(liveSnap.jobs);
  assert.ok(liveSnap.jobs.some((j) => /forward\s+deployed/i.test(j.title || "")));
  assert.ok(liveSnap.jobs.some((j) => /engineering\s+manager/i.test(j.title || "")));

  const fdeBase = {
    skills: ["Python", "SQL", "AWS"],
    preferred_roles: ["Forward Deployed Engineer", "Software Engineer"],
    preferred_locations: ["Canada"],
    work_arrangements: ["remote", "hybrid"],
    limit: 25,
  };
  for (const mode of ["legacy", "contextual"]) {
    const without = matchProfileWithMode(snapshot, { ...fdeBase, ranking_mode: mode });
    const withEx = matchProfileWithMode(snapshot, {
      ...fdeBase,
      ranking_mode: mode,
      exclusions: ["forward deployed"],
    });
    assert.ok(
      without.matches.some((m) => /forward\s+deployed/i.test(m.title)),
      `${mode}: expected FDE titles without exclusion`,
    );
    assert.ok(
      !withEx.matches.some((m) => /forward\s+deployed/i.test(m.title)),
      `${mode}: forward deployed exclusion must drop FDE titles`,
    );
    assert.ok(
      !withEx.matches.some((m) => m.id === "e47f4330f80f3731"),
      `${mode}: Hopper Forward Deployed must be excluded`,
    );
  }

  const emBase = {
    skills: ["Python", "AWS", "LLM"],
    preferred_roles: ["Software Engineer", "Engineering Manager"],
    preferred_locations: ["Canada"],
    work_arrangements: ["remote", "hybrid"],
    limit: 25,
  };
  for (const mode of ["legacy", "contextual"]) {
    const without = matchProfileWithMode(snapshot, { ...emBase, ranking_mode: mode });
    const withEx = matchProfileWithMode(snapshot, {
      ...emBase,
      ranking_mode: mode,
      exclusions: ["engineering manager"],
    });
    assert.ok(
      without.matches.some((m) => /engineering\s+manager/i.test(m.title)),
      `${mode}: expected Engineering Manager without exclusion`,
    );
    assert.ok(
      !withEx.matches.some((m) => /engineering\s+manager/i.test(m.title)),
      `${mode}: engineering manager exclusion must drop EM titles`,
    );
  }

  // No synonym expansion: people management ≠ engineering manager.
  const synonym = matchProfileWithMode(snapshot, {
    ...emBase,
    ranking_mode: "contextual",
    exclusions: ["people management"],
  });
  assert.ok(
    synonym.matches.some((m) => /engineering\s+manager/i.test(m.title)),
    "people management must not synonym-match Engineering Manager",
  );
});

test("omitted exclusions are bit-identical to 0bfbcff on 547-job snapshot", async () => {
  // Shallow-CI safe: vendored 0bfbcff sources in test/fixtures, mirrored for esbuild.
  const mirror = join(root, "test/.cache/baseline_0bfbcff");
  mkdirSync(mirror, { recursive: true });
  writeFileSync(join(mirror, "match.ts"), readFileSync(join(root, "test/fixtures/match_0bfbcff.ts"), "utf8"));
  writeFileSync(
    join(mirror, "match_contextual.ts"),
    readFileSync(join(root, "test/fixtures/match_contextual_0bfbcff.ts"), "utf8"),
  );
  for (const dep of ["types.ts", "search.ts", "job_intelligence.ts", "capability_ontology.ts"]) {
    writeFileSync(join(mirror, dep), readFileSync(join(root, "src", dep), "utf8"));
  }
  // capability_ontology imports ../data/ — mirror that relative path from mirror/
  mkdirSync(join(mirror, "../data"), { recursive: true });
  // mirror is test/.cache/baseline_0bfbcff → ../data is test/.cache/data; point at api/data via copy
  const dataDir = join(root, "test/.cache/data");
  mkdirSync(dataDir, { recursive: true });
  writeFileSync(
    join(dataDir, "capability_ontology.json"),
    readFileSync(join(root, "data/capability_ontology.json"), "utf8"),
  );

  const oldBundle = join(root, "test/.cache/match_0bfbcff.bundle.mjs");
  const buildOld = spawnSync(
    "npx",
    [
      "--yes",
      "esbuild",
      join(mirror, "match_contextual.ts"),
      "--bundle",
      "--platform=neutral",
      "--format=esm",
      `--outfile=${oldBundle}`,
    ],
    { cwd: root, encoding: "utf8" },
  );
  assert.equal(buildOld.status, 0, buildOld.stderr || buildOld.stdout);
  const oldMod = await import(pathToFileURL(oldBundle).href + `?t=${Date.now()}`);
  const oldMatch = oldMod.matchProfileWithMode;

  function scoringFingerprint(result) {
    // See citation-formatting identity test: confidence may move with skill-alias
    // precision; scores/order must stay stable vs the vendored baseline.
    return result.matches.map((m) => ({
      id: m.id,
      match_score: m.match_score,
      score_breakdown: m.score_breakdown ?? null,
      ranking_mode: m.ranking_mode ?? null,
    }));
  }

  const statedIc = {
    skills: [
      "Python",
      "SQL",
      "Databricks",
      "AWS",
      "Terraform",
      "RAG",
      "MCP",
      "LLM",
      "LangChain",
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
    experience_summary:
      "Hands-on senior IC: Databricks lakehouse, Python/SQL pipelines, AWS/Terraform, RAG/MCP/LLM agent systems.",
    career_direction: "Hands-on senior IC applied AI and data platform engineering; not people management.",
    capability_domains: ["data_engineering", "applied_ai", "customer_facing"],
    hard_requirements: ["Python"],
  };
  const diagnosticEm = {
    ...statedIc,
    preferred_roles: [
      "Senior Data Engineer",
      "Applied AI Engineer",
      "Forward Deployed Engineer",
      "Engineering Manager",
    ],
  };
  delete diagnosticEm.seniority;
  const partial = {
    skills: ["Python", "SQL", "Databricks", "AWS", "Terraform", "RAG", "MCP"],
    years_experience: 5,
    preferred_roles: ["Senior Data Engineer", "Applied AI Engineer"],
    preferred_locations: ["Ontario", "Canada"],
    work_arrangements: ["remote", "hybrid"],
    seniority: "senior",
    limit: 25,
    experience_summary: "Senior data engineer with Databricks and AWS.",
    capability_domains: ["data_engineering", "applied_ai"],
    hard_requirements: ["Python"],
  };
  const omitSeniority = { ...statedIc };
  delete omitSeniority.seniority;
  const noExperienceProjects = { ...statedIc };
  // already has no experience/projects arrays

  const snapshot = snap(liveSnap.jobs);
  assert.equal(liveSnap.jobs.length, 547);
  const profiles = [
    ["stated_ic", statedIc],
    ["diagnostic_em", diagnosticEm],
    ["partial", partial],
    ["omit_seniority", omitSeniority],
    ["stated_no_exp_projects", noExperienceProjects],
  ];
  const modes = ["legacy", "contextual", "fast", "deep"];
  // Also explicit omit of exclusions key vs empty array
  for (const [name, profile] of profiles) {
    for (const mode of modes) {
      for (const exclVariant of [undefined, []]) {
        const input = { ...profile, ranking_mode: mode };
        if (exclVariant === undefined) delete input.exclusions;
        else input.exclusions = exclVariant;
        const before = oldMatch(snapshot, input);
        const after = matchProfileWithMode(snapshot, input);
        assert.deepEqual(
          scoringFingerprint(after),
          scoringFingerprint(before),
          `omit-exclusions identity failed for ${name}/${mode}/excl=${exclVariant === undefined ? "omit" : "[]"}`,
        );
        assert.equal(after.ranking_mode, before.ranking_mode);
        assert.equal(after.ranker_version, before.ranker_version);
      }
    }
  }
});
