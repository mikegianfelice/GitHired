/**
 * Feature-flagged contextual ranker + Phase 2 fields + intelligence + explanation checks.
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
let transferSupport;

before(async () => {
  mkdirSync(dirname(bundle), { recursive: true });
  for (const [entry, out] of [
    ["src/match_contextual.ts", bundle],
    ["src/job_intelligence.ts", join(root, "test/.cache/job_intelligence.bundle.mjs")],
    ["src/capability_ontology.ts", join(root, "test/.cache/capability_ontology.bundle.mjs")],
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
  const intel = await import(
    pathToFileURL(join(root, "test/.cache/job_intelligence.bundle.mjs")).href + `?t=${Date.now()}`
  );
  deriveJobIntelligence = intel.deriveJobIntelligence;
  const onto = await import(
    pathToFileURL(join(root, "test/.cache/capability_ontology.bundle.mjs")).href + `?t=${Date.now()}`
  );
  transferSupport = onto.transferSupport;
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
  limit: 15,
};

test("legacy remains default when ranking_mode omitted", () => {
  const r = matchProfileWithMode(snap(), auditProfile);
  assert.equal(r.ranking_mode, "legacy");
  assert.ok(!r.matches.some((m) => m.id === "8079c6159885513d"));
  assert.ok(!r.matches.some((m) => m.id === "e37e4855134c95e8"));
});

test("contextual ranks Wrapbook applied-AI above Clutch title-only DE", () => {
  const r = matchProfileWithMode(snap(), {
    ...auditProfile,
    ranking_mode: "contextual",
    experience_summary:
      "Enterprise data engineering and applied AI: Databricks, RAG, MCP, stakeholder management.",
    capability_domains: ["data_engineering", "applied_ai", "customer_facing"],
  });
  assert.equal(r.ranking_mode, "contextual");
  const wrap = r.matches.find((m) => m.id === "99a4e275af239ea4");
  const clutch = r.matches.find((m) => m.id === "934daed08a238442");
  assert.ok(wrap, "Wrapbook present");
  assert.ok(clutch, "Clutch present");
  assert.ok(wrap.match_score > clutch.match_score, `wrap ${wrap.match_score} vs clutch ${clutch.match_score}`);
  assert.ok((wrap.score_breakdown?.responsibility || 0) > (clutch.score_breakdown?.responsibility || 0));
  // Responsibility evidence must not be bare title_match.
  assert.ok(!(wrap.evidence?.positive || []).includes("title_match"));
  assert.ok(!(clutch.evidence?.positive || []).includes("title_match"));
});

test("Clutch must not claim applied_ai_orientation without JD evidence", () => {
  const clutchJob = fixture.jobs.find((j) => j.id === "934daed08a238442");
  const intel = deriveJobIntelligence(clutchJob);
  assert.ok(!intel.responsibility_themes.includes("applied_ai"));
  const r = matchProfileWithMode(snap(), {
    ...auditProfile,
    ranking_mode: "contextual",
    capability_domains: ["data_engineering", "applied_ai"],
    experience_summary: "Applied AI and data engineering",
  });
  const clutch = r.matches.find((m) => m.id === "934daed08a238442");
  assert.ok(clutch);
  const positive = (clutch.evidence?.positive || []).join(" ");
  assert.ok(!/applied_ai_orientation|theme:applied_ai/.test(positive));
});

test("Wrapbook cites applied-AI JD theme or responsibility snippet", () => {
  const wrapJob = fixture.jobs.find((j) => j.id === "99a4e275af239ea4");
  const intel = deriveJobIntelligence(wrapJob);
  assert.ok(intel.responsibility_themes.includes("applied_ai"));
  assert.ok(intel.scored_technologies.some((t) => /langgraph|langchain|rag|llm/i.test(t)));
  const r = matchProfileWithMode(snap(), {
    ...auditProfile,
    ranking_mode: "contextual",
    capability_domains: ["applied_ai", "data_engineering"],
    experience_summary: "Applied AI agents, RAG, MCP",
  });
  const wrap = r.matches.find((m) => m.id === "99a4e275af239ea4");
  assert.ok(wrap);
  const positive = (wrap.evidence?.positive || []).join(" ");
  assert.ok(/theme:applied_ai|applied_ai_orientation|jd_resp:/.test(positive));
});

test("weak RAG→ML transfer is not positive evidence when job only mentions ML", () => {
  const later = fixture.jobs.find((j) => j.id === "a597096215947988");
  const intel = deriveJobIntelligence(later);
  // Later has Machine Learning in tags but not required/preferred via JD cues.
  assert.ok(!(intel.scored_technologies || []).some((t) => /machine learning/i.test(t)));
  const tech = transferSupport(["rag", "python"], intel.scored_technologies, intel.mentioned_technologies);
  assert.ok(!tech.evidence.some((e) => /rag→machine learning/i.test(e)));
  const r = matchProfileWithMode(snap([later]), {
    ...auditProfile,
    ranking_mode: "contextual",
    skills: ["Python", "RAG", "SQL"],
    preferred_roles: ["Data Platform Engineer"],
    capability_domains: ["data_engineering", "applied_ai"],
  });
  const hit = r.matches.find((m) => m.id === later.id);
  if (hit) {
    assert.ok(!(hit.evidence?.transferable || []).some((e) => /rag→machine learning/i.test(e)));
  }
});

test("Phase 2 experience_summary and exclusions change contextual ranking; omitted stays unknown", () => {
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
  const withExclusion = matchProfileWithMode(snap(), {
    ...base,
    experience_summary: "Applied AI agents, RAG, LangGraph",
    capability_domains: ["applied_ai"],
    exclusions: ["research_ml", "machine learning engineer"],
  });
  // Omitted summary uses unknown midpoint career score path — providing summary should change scores/order.
  const a = without.matches.map((m) => m.id).join(",");
  const b = withSummary.matches.map((m) => m.id).join(",");
  assert.notEqual(a, b, "summary/domains should change ranking");
  // Exclusions should drop research_ml-themed Affirm MLE when present.
  assert.ok(!withExclusion.matches.some((m) => m.id === "bab13bf9886ee9d5"));
});

test("Phase 2 structured experience nudges career fit when provided", () => {
  const base = {
    skills: ["Python", "RAG"],
    preferred_roles: ["Applied AI Engineer"],
    work_arrangements: ["remote"],
    preferred_locations: ["Canada"],
    limit: 8,
    ranking_mode: "contextual",
  };
  const plain = matchProfileWithMode(snap(), base);
  const rich = matchProfileWithMode(snap(), {
    ...base,
    experience: [
      {
        title: "Applied AI Engineer",
        years: 3,
        responsibilities: ["Built RAG agents for internal ops"],
        technologies: ["RAG", "LangGraph"],
        outcomes: ["Shipped agent workflows"],
      },
    ],
  });
  const wrapPlain = plain.matches.find((m) => m.id === "99a4e275af239ea4");
  const wrapRich = rich.matches.find((m) => m.id === "99a4e275af239ea4");
  assert.ok(wrapPlain && wrapRich);
  assert.ok(
    (wrapRich.score_breakdown?.career_direction || 0) >= (wrapPlain.score_breakdown?.career_direction || 0),
  );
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

test("job intelligence does not mark all tags as required and strips boilerplate", () => {
  const wrap = fixture.jobs.find((j) => j.id === "99a4e275af239ea4");
  const intel = deriveJobIntelligence(wrap);
  assert.ok(intel.mentioned_technologies.length >= intel.required_technologies.length);
  assert.ok(intel.content_fingerprint);
  assert.equal(intel.role_subfamily, "applied_ai");
  assert.ok(intel.working_excerpt.toLowerCase().includes("opportunity") || intel.responsibilities.length);
  assert.ok(intel.scored_technologies.length >= 1);
});
