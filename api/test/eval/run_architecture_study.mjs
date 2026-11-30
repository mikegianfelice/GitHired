#!/usr/bin/env node
/**
 * Holdout error analysis + eval-only architecture study.
 * Does NOT change production scoring or the ship gate.
 *
 * Usage (from api/): node test/eval/run_architecture_study.mjs
 */
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
  ndcgAt,
  percentile,
  precisionAt,
  recallAt,
} from "./metrics.mjs";
import {
  PREDECLARED_HYPERPARAMS,
  calibratedBlend,
  confidenceAdaptiveBlend,
  evidenceAwarePenalty,
  reciprocalRankFusion,
  unionRerank,
  unknownCautiousRerank,
} from "./architectures.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "../..");
const fixtures = join(root, "test/fixtures");
const outDir = join(root, "test/eval/out");
mkdirSync(outDir, { recursive: true });

const bundle = join(root, "test/.cache/eval_match.bundle.mjs");
mkdirSync(dirname(bundle), { recursive: true });
const build = spawnSync(
  "npx",
  ["--yes", "esbuild", "src/match_contextual.ts", "--bundle", "--platform=neutral", "--format=esm", `--outfile=${bundle}`],
  { cwd: root, encoding: "utf8" },
);
if (build.status !== 0) {
  console.error(build.stderr || build.stdout);
  process.exit(1);
}
const mod = await import(pathToFileURL(bundle).href + `?t=${Date.now()}`);
const { matchProfileWithMode } = mod;

const snapDoc = JSON.parse(readFileSync(join(fixtures, "eval_snapshot_16d8cffe62f809d4.json"), "utf8"));
const personasDoc = JSON.parse(readFileSync(join(fixtures, "eval_personas.json"), "utf8"));
const labelsDoc = JSON.parse(readFileSync(join(fixtures, "eval_labels.json"), "utf8"));
const baseline = JSON.parse(readFileSync(join(__dirname, "baseline_report.json"), "utf8"));
const jobById = Object.fromEntries(snapDoc.jobs.map((j) => [j.id, j]));

const holdoutSnapshot = {
  schema_version: 1,
  dataset_id: snapDoc.dataset_id,
  generated_at: snapDoc.generated_at,
  usd_to_cad: snapDoc.usd_to_cad || 1.35,
  jobs: snapDoc.jobs,
  companies: [],
  stats: {},
};

const SLICE_DEFS = {
  sparse_profiles: {
    persona_ids: ["sparse_profile", "emptyish_explorer"],
    note: "Few skills / missing seniority",
  },
  rich_profiles: {
    persona_ids: ["enterprise_data_consulting", "audit_ontario_de_ai"],
    note: "experience_summary / capability_domains or dense skill+role stack",
  },
  career_changers: {
    persona_ids: ["career_changer"],
    note: "Only one holdout persona — slice is thin",
  },
  conventional_engineering: {
    persona_ids: [
      "junior_fullstack",
      "senior_backend",
      "senior_frontend",
      "platform_engineer",
      "staff_platform",
      "junior_sre",
    ],
    note: "SWE / platform / SRE conventional tracks",
  },
  applied_ai_roles: {
    persona_ids: ["applied_ai", "solutions_architect", "ml_platform"],
    note: "Applied AI / solutions / ML platform intent",
  },
  forward_deployed_roles: {
    persona_ids: ["forward_deployed", "fde_public_sector"],
    note: "FDE-focused personas",
  },
  data_engineering_roles: {
    persona_ids: ["senior_data_engineer", "analytics_engineer", "specialized_databricks"],
    note: "DE / analytics / lakehouse",
  },
};

function labelsFor(labels, personaId) {
  const rows = labels.filter((l) => l.persona_id === personaId);
  const map = new Map();
  for (const r of rows) map.set(r.job_id, r.relevance);
  return map;
}

function mean(xs) {
  const v = xs.filter((x) => x != null && Number.isFinite(x));
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
}

function bootstrapCi(values, statistic = mean, nBoot = 2000, alpha = 0.05) {
  const v = values.filter((x) => x != null && Number.isFinite(x));
  if (v.length < 2) return { point: mean(v), lo: null, hi: null, n: v.length };
  const point = statistic(v);
  const boots = [];
  for (let i = 0; i < nBoot; i++) {
    const sample = [];
    for (let j = 0; j < v.length; j++) sample.push(v[Math.floor(Math.random() * v.length)]);
    boots.push(statistic(sample));
  }
  boots.sort((a, b) => a - b);
  const lo = boots[Math.floor((alpha / 2) * nBoot)];
  const hi = boots[Math.floor((1 - alpha / 2) * nBoot)];
  return { point, lo, hi, n: v.length };
}

function pairedDiffs(aRows, bRows, key) {
  const byA = Object.fromEntries(aRows.map((r) => [r.persona_id, r]));
  const diffs = [];
  for (const r of bRows) {
    const a = byA[r.persona_id];
    if (!a || a[key] == null || r[key] == null) continue;
    diffs.push(r[key] - a[key]);
  }
  return diffs;
}

function categorizeFailure({ job, match, label, entered, left }) {
  const bd = match?.score_breakdown || {};
  const unk = match?.evidence?.unknown || [];
  const pos = (match?.evidence?.positive || []).join(" ");
  const neg = (match?.evidence?.negative || []).join(" ");
  const title = (job?.title || match?.title || "").toLowerCase();
  const primaryHints = [];

  if (neg.match(/people_manager|seniority|junior/i) || (bd.seniority != null && bd.seniority <= 0.2)) {
    primaryHints.push("seniority");
  }
  if (unk.includes("responsibilities_unverified") || (bd.responsibility != null && bd.responsibility <= 0.45)) {
    primaryHints.push("insufficient_evidence");
  }
  if (/theme:|jd_resp:|applied_ai|forward_deployed|data_engineering|research_ml|mismatch/.test(pos + neg)) {
    primaryHints.push("responsibility_alignment");
  }
  if ((bd.technical != null && bd.technical >= 0.9 && (label == null || label < 2)) || /direct_skill:/.test(pos)) {
    primaryHints.push("technical_qualifications");
  }
  if (/transferable|xfer|→/.test(pos + (match?.evidence?.transferable || []).join(" "))) {
    primaryHints.push("transferable_capabilities");
  }
  if (match && match.match_score >= 78 && (label == null || label < 2)) {
    primaryHints.push("score_saturation");
  }
  if (job && (job.remote_scope === "global" || match?.remote_scope === "global")) {
    primaryHints.push("eligibility");
  }

  // Choose one primary: prefer responsibility, then evidence, seniority, technical, saturation, transferable, eligibility
  const order = [
    "responsibility_alignment",
    "insufficient_evidence",
    "seniority",
    "technical_qualifications",
    "score_saturation",
    "transferable_capabilities",
    "eligibility",
  ];
  let primary = order.find((c) => primaryHints.includes(c)) || "responsibility_alignment";
  if (entered && label == null) {
    // Unlabeled entrant: often insufficient evidence / responsibility stretch
    if (unk.includes("responsibilities_unverified")) primary = "insufficient_evidence";
    else if (/theme:applied_ai|theme:forward_deployed/.test(pos) && !/data engineer|forward deployed|applied ai/i.test(title)) {
      primary = "responsibility_alignment";
    }
  }
  if (left && label >= 2) {
    // Relevant left top-5: often crowded out by theme-boosted adjacency
    primary = "responsibility_alignment";
  }
  const secondary = primaryHints.filter((c) => c !== primary);
  return { primary, secondary };
}

function evaluateList(matches, labelMap) {
  const ids = matches.map((m) => m.id);
  const has = [...labelMap.keys()].length >= 3;
  return {
    ndcg5: has ? ndcgAt(ids, labelMap, 5) : null,
    ndcg10: has ? ndcgAt(ids, labelMap, 10) : null,
    p1: has ? precisionAt(ids, labelMap, 1, 2) : null,
    p3: has ? precisionAt(ids, labelMap, 3, 2) : null,
    p5: has ? precisionAt(ids, labelMap, 5, 2) : null,
    p10: has ? precisionAt(ids, labelMap, 10, 2) : null,
    recall50: has ? recallAt(ids, labelMap, 50, 2) : null,
  };
}

function runCorpus(snapshot, personas, labels, architectureName, fuseFn) {
  const perPersona = [];
  const latencies = [];
  for (const persona of personas) {
    const t0 = performance.now();
    const legacy = matchProfileWithMode(snapshot, { ...persona.profile, ranking_mode: "legacy", limit: 25 });
    const contextual = matchProfileWithMode(snapshot, {
      ...persona.profile,
      ranking_mode: "contextual",
      limit: 25,
    });
    let matches;
    if (architectureName === "legacy") matches = legacy.matches;
    else if (architectureName === "contextual") matches = contextual.matches;
    else matches = fuseFn(legacy.matches, contextual.matches);
    latencies.push(performance.now() - t0);
    const map = labelsFor(labels, persona.id);
    const metrics = evaluateList(matches, map);
    perPersona.push({
      persona_id: persona.id,
      category: persona.category,
      n_labels: map.size,
      ...metrics,
      top5: matches.slice(0, 5).map((m) => ({
        id: m.id,
        score: m.match_score,
        title: m.title,
        company: m.company,
        ranking_confidence: m.ranking_confidence ?? null,
        unknown: m.evidence?.unknown || [],
        positive: (m.evidence?.positive || []).slice(0, 4),
        responsibility: m.score_breakdown?.responsibility ?? null,
        technical: m.score_breakdown?.technical ?? null,
        seniority: m.score_breakdown?.seniority ?? null,
      })),
    });
  }
  const sortedLat = [...latencies].sort((a, b) => a - b);
  const macroKeys = ["ndcg5", "ndcg10", "p1", "p3", "p5", "p10", "recall50"];
  const macro = Object.fromEntries(macroKeys.map((k) => [k, mean(perPersona.map((r) => r[k]))]));
  return {
    architecture: architectureName,
    hyperparams: PREDECLARED_HYPERPARAMS,
    dataset_id: snapshot.dataset_id,
    n_personas: personas.length,
    n_jobs: snapshot.jobs.length,
    macro,
    latency_ms: {
      n: latencies.length,
      p50: percentile(sortedLat, 50),
      p95: percentile(sortedLat, 95),
      mean: mean(latencies),
    },
    inference_cost: {
      llm_usd: 0,
      note: "Deterministic CPU only; no LLM API calls.",
    },
    per_persona: perPersona,
  };
}

function p5ErrorAnalysis() {
  const failures = [];
  const counts = {};
  for (const persona of personasDoc.personas) {
    const map = labelsFor(labelsDoc.labels, persona.id);
    if (map.size < 3) continue;
    const leg = matchProfileWithMode(holdoutSnapshot, { ...persona.profile, ranking_mode: "legacy", limit: 25 });
    const ctx = matchProfileWithMode(holdoutSnapshot, {
      ...persona.profile,
      ranking_mode: "contextual",
      limit: 25,
    });
    const legP5 = precisionAt(
      leg.matches.map((m) => m.id),
      map,
      5,
      2,
    );
    const ctxP5 = precisionAt(
      ctx.matches.map((m) => m.id),
      map,
      5,
      2,
    );
    if (!(ctxP5 < legP5)) continue;

    const legTop = leg.matches.slice(0, 5);
    const ctxTop = ctx.matches.slice(0, 5);
    const legIds = new Set(legTop.map((m) => m.id));
    const ctxIds = new Set(ctxTop.map((m) => m.id));

    for (const m of ctxTop) {
      if (legIds.has(m.id)) continue;
      const label = map.has(m.id) ? map.get(m.id) : null;
      if (label != null && label >= 2) continue; // relevant entrant — not a P@5 regression failure
      const job = jobById[m.id];
      const cat = categorizeFailure({ job, match: m, label, entered: true, left: false });
      counts[cat.primary] = (counts[cat.primary] || 0) + 1;
      failures.push({
        kind: "entered_contextual_top5_unlabeled_or_irrelevant",
        persona_id: persona.id,
        job_id: m.id,
        company: m.company,
        title: m.title,
        label,
        legacy_score: leg.matches.find((x) => x.id === m.id)?.match_score ?? null,
        contextual_score: m.match_score,
        ranking_confidence: m.ranking_confidence ?? null,
        score_breakdown: m.score_breakdown || null,
        evidence: m.evidence || null,
        primary_category: cat.primary,
        secondary_tags: cat.secondary,
        why:
          label == null
            ? "Unlabeled on holdout; entered contextual top-5 and displaced a labeled relevant (contributes to P@5 drop as non-relevant under eval rules)."
            : `Labeled relevance=${label} (<2); should not occupy top-5 for P@5.`,
        persona_p5: { legacy: legP5, contextual: ctxP5 },
      });
    }

    for (const m of legTop) {
      if (ctxIds.has(m.id)) continue;
      const label = map.has(m.id) ? map.get(m.id) : null;
      if (label == null || label < 2) continue;
      const job = jobById[m.id];
      const ctxMatch = ctx.matches.find((x) => x.id === m.id);
      const cat = categorizeFailure({
        job,
        match: ctxMatch || m,
        label,
        entered: false,
        left: true,
      });
      counts[cat.primary] = (counts[cat.primary] || 0) + 1;
      failures.push({
        kind: "relevant_left_contextual_top5",
        persona_id: persona.id,
        job_id: m.id,
        company: m.company,
        title: m.title,
        label,
        legacy_score: m.match_score,
        contextual_score: ctxMatch?.match_score ?? null,
        contextual_rank: ctxMatch ? ctx.matches.findIndex((x) => x.id === m.id) + 1 : null,
        ranking_confidence: ctxMatch?.ranking_confidence ?? null,
        score_breakdown: ctxMatch?.score_breakdown || null,
        evidence: ctxMatch?.evidence || null,
        primary_category: cat.primary,
        secondary_tags: cat.secondary,
        why: `Holdout-relevant (rel=${label}) was in legacy top-5 but not contextual top-5.`,
        persona_p5: { legacy: legP5, contextual: ctxP5 },
      });
    }
  }
  return { failures, category_counts: counts, n_failures: failures.length };
}

function unknownMidpointStudy() {
  const rows = [];
  for (const persona of personasDoc.personas) {
    const ctx = matchProfileWithMode(holdoutSnapshot, {
      ...persona.profile,
      ranking_mode: "contextual",
      limit: 15,
    });
    for (const [i, m] of ctx.matches.entries()) {
      const bd = m.score_breakdown || {};
      const unk = m.evidence?.unknown || [];
      const softDemo = bd.demonstrated_experience != null && bd.demonstrated_experience >= 0.7 && bd.demonstrated_experience <= 0.75;
      const softCareer = bd.career_direction != null && Math.abs(bd.career_direction - 0.55) < 0.02;
      const softSen = bd.seniority != null && bd.seniority >= 0.55 && bd.seniority <= 0.65;
      const softResp = bd.responsibility != null && bd.responsibility <= 0.4;
      rows.push({
        persona_id: persona.id,
        rank: i + 1,
        id: m.id,
        score: m.match_score,
        ranking_confidence: m.ranking_confidence,
        unknown: unk,
        soft_demonstrated_midpoint: softDemo,
        soft_career_midpoint: softCareer,
        soft_seniority_midpoint: softSen,
        soft_responsibility_floor: softResp,
        score_breakdown: bd,
      });
    }
  }
  const top5 = rows.filter((r) => r.rank <= 5);
  const inflated = top5.filter(
    (r) =>
      r.unknown.length >= 1 &&
      (r.soft_demonstrated_midpoint || r.soft_career_midpoint || r.soft_seniority_midpoint || r.soft_responsibility_floor),
  );
  return {
    n_top5_rows: top5.length,
    n_top5_with_unknown_and_soft_midpoint: inflated.length,
    rate: top5.length ? inflated.length / top5.length : null,
    examples: inflated.slice(0, 25),
    note: "Soft midpoints (≈0.55–0.72) plus unknown flags can keep weakly evidenced jobs competitive with stronger jd_resp rows.",
  };
}

function sliceMetrics(archResults) {
  const out = {};
  for (const [slice, def] of Object.entries(SLICE_DEFS)) {
    out[slice] = { definition: def, architectures: {} };
    for (const arch of archResults) {
      const rows = arch.per_persona.filter((r) => def.persona_ids.includes(r.persona_id));
      if (!rows.length) {
        out[slice].architectures[arch.architecture] = { n: 0, note: "no personas in holdout for this slice" };
        continue;
      }
      out[slice].architectures[arch.architecture] = {
        n: rows.length,
        ndcg10: mean(rows.map((r) => r.ndcg10)),
        p5: mean(rows.map((r) => r.p5)),
        persona_ids: rows.map((r) => r.persona_id),
      };
    }
  }
  return out;
}

console.log("Running P@5 error analysis…");
const errorAnalysis = p5ErrorAnalysis();

console.log("Unknown midpoint study…");
const unknownStudy = unknownMidpointStudy();

const architectures = [
  ["legacy", null],
  ["contextual", null],
  ["calibrated_blend", (L, C) => calibratedBlend(L, C)],
  ["rrf", (L, C) => reciprocalRankFusion(L, C)],
  ["confidence_adaptive", (L, C) => confidenceAdaptiveBlend(L, C)],
  ["union_rerank", (L, C) => unionRerank(L, C)],
  ["evidence_penalty", (_L, C) => evidenceAwarePenalty(C)],
  ["unknown_cautious", (_L, C) => unknownCautiousRerank(C)],
];

console.log("Holdout architectures…");
const holdoutArch = [];
for (const [name, fn] of architectures) {
  console.log("  ", name);
  holdoutArch.push(runCorpus(holdoutSnapshot, personasDoc.personas, labelsDoc.labels, name, fn));
}

// Dev corpus
const devSnapDoc = JSON.parse(readFileSync(join(__dirname, "dev/dev_snapshot.json"), "utf8"));
const devPersonas = JSON.parse(readFileSync(join(__dirname, "dev/dev_personas.json"), "utf8"));
const devLabels = JSON.parse(readFileSync(join(__dirname, "dev/dev_labels.json"), "utf8"));
const devSnapshot = {
  schema_version: 1,
  dataset_id: devSnapDoc.dataset_id,
  generated_at: devSnapDoc.generated_at,
  usd_to_cad: devSnapDoc.usd_to_cad || 1.35,
  jobs: devSnapDoc.jobs,
  companies: [],
  stats: {},
};
console.log("Dev architectures (tuning check only)…");
const devArch = [];
for (const [name, fn] of architectures) {
  devArch.push(runCorpus(devSnapshot, devPersonas.personas, devLabels.labels, name, fn));
}

// Uncertainty: paired vs legacy on holdout
const legacyRows = holdoutArch.find((a) => a.architecture === "legacy").per_persona;
const uncertainty = {};
for (const arch of holdoutArch) {
  if (arch.architecture === "legacy") continue;
  const dN = pairedDiffs(legacyRows, arch.per_persona, "ndcg10");
  const dP = pairedDiffs(legacyRows, arch.per_persona, "p5");
  uncertainty[arch.architecture] = {
    ndcg10_minus_legacy: bootstrapCi(dN),
    p5_minus_legacy: bootstrapCi(dP),
    personas_ndcg_win: arch.per_persona.filter((r) => {
      const l = legacyRows.find((x) => x.persona_id === r.persona_id);
      return l && r.ndcg10 != null && l.ndcg10 != null && r.ndcg10 > l.ndcg10 + 1e-9;
    }).map((r) => r.persona_id),
    personas_ndcg_lose: arch.per_persona.filter((r) => {
      const l = legacyRows.find((x) => x.persona_id === r.persona_id);
      return l && r.ndcg10 != null && l.ndcg10 != null && r.ndcg10 < l.ndcg10 - 1e-9;
    }).map((r) => r.persona_id),
    personas_p5_win: arch.per_persona.filter((r) => {
      const l = legacyRows.find((x) => x.persona_id === r.persona_id);
      return l && r.p5 != null && l.p5 != null && r.p5 > l.p5 + 1e-9;
    }).map((r) => r.persona_id),
    personas_p5_lose: arch.per_persona.filter((r) => {
      const l = legacyRows.find((x) => x.persona_id === r.persona_id);
      return l && r.p5 != null && l.p5 != null && r.p5 < l.p5 - 1e-9;
    }).map((r) => r.persona_id),
  };
}

const slices = sliceMetrics(holdoutArch);

function shipGate(arch) {
  const leg = holdoutArch.find((a) => a.architecture === "legacy").macro;
  const ndcgWin = arch.macro.ndcg10 > leg.ndcg10;
  const p5Ok = arch.macro.p5 >= leg.p5;
  return {
    passes: Boolean(ndcgWin && p5Ok),
    ndcg_win: ndcgWin,
    p5_not_lose: p5Ok,
    legacy_ndcg10: leg.ndcg10,
    arch_ndcg10: arch.macro.ndcg10,
    legacy_p5: leg.p5,
    arch_p5: arch.macro.p5,
  };
}

const shipGates = Object.fromEntries(
  holdoutArch.filter((a) => a.architecture !== "legacy").map((a) => [a.architecture, shipGate(a)]),
);

// Recommendation: prefer pass ship gate; else best NDCG among those not losing P@5 within noise; else none
let recommendation = {
  architecture: null,
  passes_unchanged_ship_gate: false,
  rationale: "",
};
const passers = Object.entries(shipGates).filter(([, g]) => g.passes);
if (passers.length) {
  passers.sort((a, b) => b[1].arch_ndcg10 - a[1].arch_ndcg10);
  recommendation = {
    architecture: passers[0][0],
    passes_unchanged_ship_gate: true,
    rationale: `${passers[0][0]} wins NDCG@10 and does not lose P@5 vs legacy on holdout under the unchanged gate.`,
  };
} else {
  recommendation = {
    architecture: null,
    passes_unchanged_ship_gate: false,
    rationale:
      "No evaluated architecture passes the unchanged ship gate on holdout (NDCG@10 win AND P@5 not lose vs legacy). Do not deploy any as the production default. Contextual remains a recommended explicit opt-in for rich profiles only.",
    nearest: Object.entries(shipGates)
      .map(([name, g]) => ({
        name,
        ndcg_delta: g.arch_ndcg10 - g.legacy_ndcg10,
        p5_delta: g.arch_p5 - g.legacy_p5,
        ...g,
      }))
      .sort((a, b) => b.ndcg_delta - a.ndcg_delta || b.p5_delta - a.p5_delta),
  };
}

const report = {
  generated_at: new Date().toISOString(),
  holdout: {
    dataset_id: snapDoc.dataset_id,
    baseline_macros: {
      legacy: baseline.modes.legacy.macro,
      contextual: baseline.modes.contextual.macro,
    },
    ship_gate_rule: baseline.ship_gate?.rule,
    architectures: holdoutArch.map((a) => ({
      architecture: a.architecture,
      macro: a.macro,
      latency_ms: a.latency_ms,
      inference_cost: a.inference_cost,
      ship_gate: a.architecture === "legacy" ? null : shipGates[a.architecture],
    })),
    per_architecture_personas: Object.fromEntries(holdoutArch.map((a) => [a.architecture, a.per_persona])),
    uncertainty_vs_legacy: uncertainty,
    slices,
    p5_error_analysis: errorAnalysis,
    unknown_midpoint_study: unknownStudy,
  },
  dev: {
    note: "Separate non-holdout labeled set for hyperparameter sanity checks only. NOT ship_gate.",
    dataset_id: devSnapDoc.dataset_id,
    how_built: readFileSync(join(__dirname, "dev/README.md"), "utf8").slice(0, 1200),
    predeclared_hyperparams: PREDECLARED_HYPERPARAMS,
    architectures: devArch.map((a) => ({
      architecture: a.architecture,
      macro: a.macro,
      latency_ms: a.latency_ms,
    })),
  },
  recommendation,
  production_unchanged: {
    default_ranking_mode: "legacy",
    contextual_opt_in: true,
    scoring_code_changed: false,
    new_ranking_mode_enum_values: false,
  },
};

writeFileSync(join(outDir, "architecture_study.json"), JSON.stringify(report, null, 2));
const studiesDir = join(__dirname, "studies");
mkdirSync(studiesDir, { recursive: true });

function fmt(x) {
  return x == null || !Number.isFinite(x) ? "n/a" : x.toFixed(4);
}

let md = `# Ranking architecture study (holdout + dev)\n\n`;
md += `Generated: ${report.generated_at}\n\n`;
md += `**Production default remains \`ranking_mode=legacy\`.** Eval-only fusion architectures; production \`matchProfile\` / \`matchProfileContextual\` scoring unchanged.\n\n`;
md += `## Pre-declared hyperparameters\n\n\`\`\`json\n${JSON.stringify(PREDECLARED_HYPERPARAMS, null, 2)}\n\`\`\`\n\n`;
md += `## Holdout macros\n\n`;
md += `| Architecture | NDCG@5 | NDCG@10 | P@1 | P@3 | P@5 | P@10 | Recall@50 | Ship gate | p50/p95 ms |\n`;
md += `|---|---:|---:|---:|---:|---:|---:|---:|---|---:|\n`;
for (const a of holdoutArch) {
  const g = a.architecture === "legacy" ? "n/a (baseline)" : shipGates[a.architecture].passes ? "PASS" : "FAIL";
  md += `| ${a.architecture} | ${fmt(a.macro.ndcg5)} | ${fmt(a.macro.ndcg10)} | ${fmt(a.macro.p1)} | ${fmt(a.macro.p3)} | ${fmt(a.macro.p5)} | ${fmt(a.macro.p10)} | ${fmt(a.macro.recall50)} | ${g} | ${a.latency_ms.p50?.toFixed(1)} / ${a.latency_ms.p95?.toFixed(1)} |\n`;
}
md += `\nLLM inference cost: **$0** for all methods (deterministic CPU).\n\n`;
md += `## Recommendation\n\n${recommendation.rationale}\n\n`;
if (recommendation.architecture) md += `Winner: **${recommendation.architecture}** (still must not be enabled as default without an explicit product decision).\n\n`;
else md += `No winner for default promotion.\n\n`;

md += `## P@5 regression error analysis (contextual vs legacy)\n\n`;
md += `Category counts (primary):\n\n`;
for (const [k, v] of Object.entries(errorAnalysis.category_counts).sort((a, b) => b[1] - a[1])) {
  md += `- **${k}**: ${v}\n`;
}
md += `\nTotal failure events: ${errorAnalysis.n_failures}\n\n`;
md += `| Kind | Persona | Job | Label | L/C scores | Primary | Why |\n|---|---|---|---:|---|---|---|\n`;
for (const f of errorAnalysis.failures.slice(0, 80)) {
  md += `| ${f.kind} | ${f.persona_id} | ${f.company} / ${f.title} (\`${f.job_id}\`) | ${f.label ?? "∅"} | ${f.legacy_score}/${f.contextual_score} | ${f.primary_category} | ${f.why.replace(/\|/g, "/")} |\n`;
}

md += `\n## Unknown midpoint inflation\n\n`;
md += `Among contextual top-5 rows: ${unknownStudy.n_top5_with_unknown_and_soft_midpoint}/${unknownStudy.n_top5_rows} (${fmt(unknownStudy.rate)}) show ≥1 unknown flag plus a soft midpoint component. ${unknownStudy.note}\n\n`;

md += `## Slices (holdout)\n\n`;
for (const [slice, body] of Object.entries(slices)) {
  md += `### ${slice}\nPersonas: ${body.definition.persona_ids.join(", ")} — ${body.definition.note}\n\n`;
  md += `| Arch | n | NDCG@10 | P@5 |\n|---|---:|---:|---:|\n`;
  for (const [arch, row] of Object.entries(body.architectures)) {
    if (!row.n) {
      md += `| ${arch} | 0 | n/a | n/a |\n`;
      continue;
    }
    md += `| ${arch} | ${row.n} | ${fmt(row.ndcg10)} | ${fmt(row.p5)} |\n`;
  }
  md += `\n`;
}

md += `## Uncertainty vs legacy (paired persona diffs, bootstrap 95% CI)\n\n`;
for (const [arch, u] of Object.entries(uncertainty)) {
  md += `### ${arch}\n`;
  md += `- ΔNDCG@10: ${fmt(u.ndcg10_minus_legacy.point)} [${fmt(u.ndcg10_minus_legacy.lo)}, ${fmt(u.ndcg10_minus_legacy.hi)}] (n=${u.ndcg10_minus_legacy.n})\n`;
  md += `- ΔP@5: ${fmt(u.p5_minus_legacy.point)} [${fmt(u.p5_minus_legacy.lo)}, ${fmt(u.p5_minus_legacy.hi)}] (n=${u.p5_minus_legacy.n})\n`;
  md += `- NDCG wins: ${u.personas_ndcg_win.join(", ") || "(none)"}\n`;
  md += `- NDCG losses: ${u.personas_ndcg_lose.join(", ") || "(none)"}\n`;
  md += `- P@5 wins: ${u.personas_p5_win.join(", ") || "(none)"}\n`;
  md += `- P@5 losses: ${u.personas_p5_lose.join(", ") || "(none)"}\n\n`;
}

md += `## Dev macros (NOT ship gate)\n\n`;
md += `| Architecture | NDCG@10 | P@5 |\n|---|---:|---:|\n`;
for (const a of devArch) {
  md += `| ${a.architecture} | ${fmt(a.macro.ndcg10)} | ${fmt(a.macro.p5)} |\n`;
}
md += `\nSee \`api/test/eval/dev/README.md\` for construction.\n`;

writeFileSync(join(outDir, "architecture_study.md"), md);
writeFileSync(join(studiesDir, "architecture_study.md"), md);
console.log("Wrote", join(outDir, "architecture_study.json"));
console.log("Wrote", join(outDir, "architecture_study.md"));
console.log("Wrote", join(studiesDir, "architecture_study.md"));
console.log("Recommendation:", recommendation.rationale);
