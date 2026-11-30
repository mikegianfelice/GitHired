#!/usr/bin/env node
/**
 * ChatGPT-case regression suite runner.
 * Eval-only prototypes; production scoring unchanged except when this file
 * imports the live matchProfileWithMode bundle for baselines.
 *
 * Usage (from api/): node test/eval/chatgpt_cases/run_suite.mjs
 */
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { ndcgAt, percentile, precisionAt, recallAt } from "../metrics.mjs";
import {
  protoAppliedAiTitleRescue,
  protoCombined,
  protoConfidenceTech,
  protoDemonstratedEvidence,
  protoMgmtIcAlignment,
  protoSeniorityLevels,
} from "./prototypes.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "../../..");
const fixtures = join(root, "test/fixtures");
const studies = join(root, "test/eval/studies");
mkdirSync(studies, { recursive: true });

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

const suiteSnap = JSON.parse(readFileSync(join(__dirname, "suite_snapshot.json"), "utf8"));
const personasDoc = JSON.parse(readFileSync(join(__dirname, "suite_personas.json"), "utf8"));
const labelsDoc = JSON.parse(readFileSync(join(__dirname, "suite_labels.json"), "utf8"));
const baseline = JSON.parse(readFileSync(join(root, "test/eval/baseline_report.json"), "utf8"));

const holdoutSnapDoc = JSON.parse(
  readFileSync(join(fixtures, "eval_snapshot_16d8cffe62f809d4.json"), "utf8"),
);
const holdoutPersonas = JSON.parse(readFileSync(join(fixtures, "eval_personas.json"), "utf8"));
const holdoutLabels = JSON.parse(readFileSync(join(fixtures, "eval_labels.json"), "utf8"));

const snapshot = {
  schema_version: 1,
  dataset_id: suiteSnap.dataset_id,
  generated_at: suiteSnap.generated_at,
  usd_to_cad: suiteSnap.usd_to_cad || 1.35,
  jobs: suiteSnap.jobs,
  companies: [],
  stats: {},
};
const jobById = Object.fromEntries(suiteSnap.jobs.map((j) => [j.id, j]));

const primary = personasDoc.personas.find((p) => p.id === labelsDoc.persona_id);
if (!primary) {
  console.error("primary persona missing");
  process.exit(1);
}
const labelMap = new Map(labelsDoc.labels.map((l) => [l.job_id, l.relevance]));

function mean(xs) {
  const v = xs.filter((x) => x != null && Number.isFinite(x));
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
}

function metricsFor(rankedIds) {
  return {
    p_at_1: precisionAt(rankedIds, labelMap, 1),
    p_at_3: precisionAt(rankedIds, labelMap, 3),
    p_at_5: precisionAt(rankedIds, labelMap, 5),
    p_at_10: precisionAt(rankedIds, labelMap, 10),
    ndcg_at_5: ndcgAt(rankedIds, labelMap, 5),
    ndcg_at_10: ndcgAt(rankedIds, labelMap, 10),
    recall_at_50: recallAt(rankedIds, labelMap, 50),
  };
}

function timeMatch(mode) {
  const t0 = performance.now();
  const r = matchProfileWithMode(snapshot, {
    ...primary.profile,
    ranking_mode: mode,
  });
  const ms = performance.now() - t0;
  return { result: r, ms };
}

const modes = {};
for (const mode of ["legacy", "contextual", "fast", "deep"]) {
  const { result, ms } = timeMatch(mode);
  modes[mode] = {
    ranking_mode: result.ranking_mode,
    ranker_version: result.ranker_version,
    ms: Math.round(ms * 100) / 100,
    n: result.matches.length,
    result_level_modes: [...new Set(result.matches.map((m) => m.ranking_mode))],
    top: result.matches.slice(0, 10).map((m, i) => ({
      rank: i + 1,
      id: m.id,
      company: m.company,
      title: m.title,
      score: m.match_score,
      bd: m.score_breakdown || null,
      conf: m.ranking_confidence ?? null,
      unk: m.evidence?.unknown || [],
      neg: m.evidence?.negative || [],
      pos_sample: (m.evidence?.positive || []).slice(0, 3),
    })),
    metrics: metricsFor(result.matches.map((m) => m.id)),
    matches: result.matches,
  };
}

const ctxMatches = modes.contextual.matches;
const prototypes = {
  eval_proto_mgmt_ic: protoMgmtIcAlignment(ctxMatches, jobById, primary.profile, 25),
  eval_proto_seniority_levels: protoSeniorityLevels(ctxMatches, jobById, primary.profile, 25),
  eval_proto_confidence_tech: protoConfidenceTech(ctxMatches, 25),
  eval_proto_demonstrated: protoDemonstratedEvidence(ctxMatches, primary.profile, 25),
  eval_proto_applied_ai_rescue: protoAppliedAiTitleRescue(ctxMatches, jobById, 25),
  eval_proto_combined: protoCombined(ctxMatches, jobById, primary.profile, 25),
};

const protoReports = {};
for (const [name, matches] of Object.entries(prototypes)) {
  protoReports[name] = {
    metrics: metricsFor(matches.map((m) => m.id)),
    top: matches.slice(0, 10).map((m, i) => ({
      rank: i + 1,
      id: m.id,
      company: m.company,
      title: m.title,
      score: m.match_score,
      bd: m.score_breakdown || null,
    })),
  };
}

// Diagnostic fingerprint (not labeled metrics)
const diag = personasDoc.personas.find((p) => p.id === "diagnostic_omitted_seniority_with_em_role");
const diagResult = matchProfileWithMode(snapshot, {
  ...diag.profile,
  ranking_mode: "contextual",
});
const procurify = diagResult.matches.find((m) => m.id === "40a2642d8ef93bb9");
const fingerprint = {
  note: "Diagnostic only — not exact ChatGPT args. Closest local Procurify fingerprint.",
  procurify_rank: procurify ? diagResult.matches.indexOf(procurify) + 1 : null,
  procurify_score: procurify?.match_score ?? null,
  responsibility: procurify?.score_breakdown?.responsibility ?? null,
  technical: procurify?.score_breakdown?.technical ?? null,
  confidence: procurify?.ranking_confidence ?? null,
  unknown: procurify?.evidence?.unknown ?? null,
};

// Holdout non-tuning check for contextual + combined prototype (macro over holdout personas)
function holdoutMacro(rankFn) {
  const holdoutSnapshot = {
    schema_version: 1,
    dataset_id: holdoutSnapDoc.dataset_id,
    generated_at: holdoutSnapDoc.generated_at,
    usd_to_cad: holdoutSnapDoc.usd_to_cad || 1.35,
    jobs: holdoutSnapDoc.jobs,
    companies: [],
    stats: {},
  };
  const holdJobById = Object.fromEntries(holdoutSnapDoc.jobs.map((j) => [j.id, j]));
  const pAt5 = [];
  const ndcg10 = [];
  for (const persona of holdoutPersonas.personas || []) {
    const labels = (holdoutLabels.labels || []).filter((l) => l.persona_id === persona.id);
    // Match run_eval.mjs: only personas with ≥3 labels enter the macro average.
    if (labels.length < 3) continue;
    const lm = new Map(labels.map((l) => [l.job_id, l.relevance]));
    const contextual = matchProfileWithMode(holdoutSnapshot, {
      ...persona.profile,
      ranking_mode: "contextual",
      limit: 25,
    });
    const legacy = matchProfileWithMode(holdoutSnapshot, {
      ...persona.profile,
      ranking_mode: "legacy",
      limit: 25,
    });
    const ranked = rankFn({ legacy: legacy.matches, contextual: contextual.matches, persona, holdJobById });
    const ids = ranked.map((m) => m.id);
    pAt5.push(precisionAt(ids, lm, 5, 2));
    ndcg10.push(ndcgAt(ids, lm, 10));
  }
  return {
    macro_p_at_5: mean(pAt5),
    macro_ndcg_at_10: mean(ndcg10),
    n_personas: pAt5.length,
  };
}

const holdoutCheck = {
  note: "Non-tuning check only. Holdout was not used to choose the method. Ship gate unchanged.",
  baseline_legacy_p5: baseline?.modes?.legacy?.macro?.p5 ?? null,
  baseline_legacy_ndcg10: baseline?.modes?.legacy?.macro?.ndcg10 ?? null,
  baseline_contextual_p5: baseline?.modes?.contextual?.macro?.p5 ?? null,
  baseline_contextual_ndcg10: baseline?.modes?.contextual?.macro?.ndcg10 ?? null,
  contextual: holdoutMacro(({ contextual }) => contextual),
  eval_proto_combined: holdoutMacro(({ contextual, persona, holdJobById }) =>
    protoCombined(contextual, holdJobById, persona.profile || persona, 25),
  ),
};

const namedCaseRanks = {};
const namedIds = labelsDoc.labels.map((l) => l.job_id);
for (const mode of ["legacy", "contextual", "deep"]) {
  const matches = modes[mode].matches;
  namedCaseRanks[mode] = {};
  for (const id of namedIds) {
    const idx = matches.findIndex((m) => m.id === id);
    namedCaseRanks[mode][id] =
      idx >= 0
        ? {
            rank: idx + 1,
            score: matches[idx].match_score,
            bd: matches[idx].score_breakdown || null,
            conf: matches[idx].ranking_confidence ?? null,
            unk: matches[idx].evidence?.unknown || [],
            neg: matches[idx].evidence?.negative || [],
          }
        : { rank: null, score: null };
  }
}

const fastIdentical =
  modes.fast.matches.map((m) => `${m.id}:${m.match_score}`).join("|") ===
  modes.contextual.matches.map((m) => `${m.id}:${m.match_score}`).join("|");

const report = {
  generated_at: new Date().toISOString(),
  suite: "chatgpt_cases",
  dataset_id: suiteSnap.dataset_id,
  n_jobs: suiteSnap.jobs.length,
  primary_persona: primary.id,
  reproduction: {
    exact_chatgpt_args_reconstructed: false,
    statement:
      "Could not reconstruct exact ChatGPT MCP arguments. Primary persona encodes stated intent only. Diagnostic persona approximates Procurify fingerprint (omit seniority + Engineering Manager in preferred_roles).",
    fingerprint,
    fast_scores_identical_to_contextual: fastIdentical,
    fast_result_level_modes: modes.fast.result_level_modes,
  },
  latency_ms: {
    legacy: modes.legacy.ms,
    contextual: modes.contextual.ms,
    fast: modes.fast.ms,
    deep: modes.deep.ms,
  },
  suite_metrics: {
    legacy: modes.legacy.metrics,
    contextual: modes.contextual.metrics,
    fast: modes.fast.metrics,
    deep: modes.deep.metrics,
    ...Object.fromEntries(Object.entries(protoReports).map(([k, v]) => [k, v.metrics])),
  },
  tops: {
    legacy: modes.legacy.top,
    contextual: modes.contextual.top,
    deep: modes.deep.top,
    ...Object.fromEntries(Object.entries(protoReports).map(([k, v]) => [k, v.top])),
  },
  named_case_ranks: namedCaseRanks,
  holdout_check: holdoutCheck,
};

writeFileSync(join(studies, "chatgpt_case_regression.json"), JSON.stringify(report, null, 2) + "\n");

function fmtMetrics(m) {
  if (!m) return "";
  const f = (x) => (x == null ? "n/a" : Number(x).toFixed(4));
  return `P@5=${f(m.p_at_5)} NDCG@10=${f(m.ndcg_at_10)} NDCG@5=${f(m.ndcg_at_5)} P@1=${f(m.p_at_1)} P@3=${f(m.p_at_3)} P@10=${f(m.p_at_10)} R@50=${f(m.recall_at_50)}`;
}

const md = [];
md.push("# ChatGPT-case regression report");
md.push("");
md.push(`Generated: ${report.generated_at}`);
md.push(`Suite jobs N=${report.n_jobs}; primary persona \`${primary.id}\`.`);
md.push("");
md.push("## Reproduction");
md.push("");
md.push(`- Exact ChatGPT args reconstructed: **${report.reproduction.exact_chatgpt_args_reconstructed}**`);
md.push(`- ${report.reproduction.statement}`);
md.push(
  `- Procurify diagnostic fingerprint: rank=${fingerprint.procurify_rank} resp=${fingerprint.responsibility} tech=${fingerprint.technical} conf=${fingerprint.confidence} unk=${JSON.stringify(fingerprint.unknown)}`,
);
md.push(
  `- fast≡contextual scores/order on suite: **${fastIdentical}**; result-level modes on fast: ${JSON.stringify(modes.fast.result_level_modes)}`,
);
md.push("");
md.push("## Suite metrics (labeled persona)");
md.push("");
md.push("| Method | Metrics |");
md.push("|--------|---------|");
for (const [k, v] of Object.entries(report.suite_metrics)) {
  md.push(`| ${k} | ${fmtMetrics(v)} |`);
}
md.push("");
md.push("## Latency (suite snapshot)");
md.push("");
for (const [k, v] of Object.entries(report.latency_ms)) md.push(`- ${k}: ${v} ms`);
md.push("");
md.push("## Holdout check (non-tuning)");
md.push("");
md.push(holdoutCheck.note);
md.push(`- contextual: P@5=${holdoutCheck.contextual.macro_p_at_5?.toFixed(4)} NDCG@10=${holdoutCheck.contextual.macro_ndcg_at_10?.toFixed(4)}`);
md.push(
  `- eval_proto_combined: P@5=${holdoutCheck.eval_proto_combined.macro_p_at_5?.toFixed(4)} NDCG@10=${holdoutCheck.eval_proto_combined.macro_ndcg_at_10?.toFixed(4)}`,
);
md.push("");
md.push("Ship gate unchanged: contextual becomes default only if NDCG@10↑ and P@5 not↓ vs legacy on frozen holdout.");
md.push("");

writeFileSync(join(studies, "chatgpt_case_regression.md"), md.join("\n") + "\n");

console.log(md.join("\n"));
console.log("\nWrote", join(studies, "chatgpt_case_regression.json"));
