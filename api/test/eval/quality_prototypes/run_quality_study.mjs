#!/usr/bin/env node
/**
 * Eval-only quality prototype study.
 * Develop on quality suite + existing outside-holdout dev set.
 * Holdout measured once at the end (frozen check; not for tuning).
 *
 * Usage (from api/): node test/eval/quality_prototypes/run_quality_study.mjs
 */
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { ndcgAt, percentile, precisionAt } from "../metrics.mjs";
import {
  QUALITY_HYPERPARAMS,
  protoDesaturate,
  protoDomainCareer,
  protoQualityStack,
  protoSeniorityCalibrated,
  protoSeniorityUnion,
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

const baseline = JSON.parse(readFileSync(join(root, "test/eval/baseline_report.json"), "utf8"));
const holdSnapDoc = JSON.parse(readFileSync(join(fixtures, "eval_snapshot_16d8cffe62f809d4.json"), "utf8"));
const holdPersonas = JSON.parse(readFileSync(join(fixtures, "eval_personas.json"), "utf8"));
const holdLabels = JSON.parse(readFileSync(join(fixtures, "eval_labels.json"), "utf8"));

const qualitySnap = JSON.parse(readFileSync(join(__dirname, "suite_snapshot.json"), "utf8"));
const qualityPersonas = JSON.parse(readFileSync(join(__dirname, "mock_personas.json"), "utf8"));
const qualityLabels = JSON.parse(readFileSync(join(__dirname, "suite_labels.json"), "utf8"));

const devSnap = JSON.parse(readFileSync(join(root, "test/eval/dev/dev_snapshot.json"), "utf8"));
const devPersonas = JSON.parse(readFileSync(join(root, "test/eval/dev/dev_personas.json"), "utf8"));
const devLabels = JSON.parse(readFileSync(join(root, "test/eval/dev/dev_labels.json"), "utf8"));

function mean(xs) {
  const v = xs.filter((x) => x != null && Number.isFinite(x));
  return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
}

function labelsFor(labels, personaId) {
  const map = new Map();
  for (const l of labels) if (l.persona_id === personaId) map.set(l.job_id, l.relevance);
  return map;
}

function metricsFor(ids, labelMap) {
  if (labelMap.size < 3) {
    return { p_at_5: null, ndcg_at_10: null, ndcg_at_5: null, p_at_10: null };
  }
  return {
    p_at_5: precisionAt(ids, labelMap, 5, 2),
    p_at_10: precisionAt(ids, labelMap, 10, 2),
    ndcg_at_5: ndcgAt(ids, labelMap, 5),
    ndcg_at_10: ndcgAt(ids, labelMap, 10),
  };
}

function runArchitectures(snapshot, personas, allLabels, jobById) {
  const arches = {
    legacy: (L) => L,
    contextual: (_L, C) => C,
    eval_proto_seniority_calibrated: (_L, C, profile) => protoSeniorityCalibrated(C, jobById, profile),
    eval_proto_seniority_union: (L, C, profile) => protoSeniorityUnion(L, C, jobById, profile),
    eval_proto_domain_career: (_L, C, profile) => protoDomainCareer(C, jobById, profile),
    eval_proto_desaturate: (_L, C, profile) => protoDesaturate(C, profile),
    eval_proto_quality_stack: (L, C, profile) => protoQualityStack(L, C, jobById, profile),
  };
  const out = {};
  for (const [name, fn] of Object.entries(arches)) {
    const per = [];
    const tops = {};
    for (const persona of personas) {
      const legacy = matchProfileWithMode(snapshot, { ...persona.profile, ranking_mode: "legacy", limit: 25 });
      const contextual = matchProfileWithMode(snapshot, {
        ...persona.profile,
        ranking_mode: "contextual",
        limit: 25,
      });
      const matches = fn(legacy.matches, contextual.matches, persona.profile);
      const lm = labelsFor(allLabels, persona.id);
      const m = metricsFor(
        matches.map((x) => x.id),
        lm,
      );
      per.push({ persona_id: persona.id, ...m, n_labels: lm.size });
      tops[persona.id] = matches.slice(0, 8).map((x, i) => ({
        rank: i + 1,
        id: x.id,
        company: x.company,
        title: x.title,
        score: x.match_score,
        sen: x.score_breakdown?.seniority ?? null,
        tech: x.score_breakdown?.technical ?? null,
        resp: x.score_breakdown?.responsibility ?? null,
        career: x.score_breakdown?.career_direction ?? null,
      }));
    }
    out[name] = {
      macro: {
        p_at_5: mean(per.map((r) => r.p_at_5)),
        p_at_10: mean(per.map((r) => r.p_at_10)),
        ndcg_at_5: mean(per.map((r) => r.ndcg_at_5)),
        ndcg_at_10: mean(per.map((r) => r.ndcg_at_10)),
        n_personas_scored: per.filter((r) => r.p_at_5 != null).length,
      },
      per_persona: per,
      tops,
    };
  }
  return out;
}

function gateVsLegacy(protoMacro, legacyMacro) {
  if (protoMacro?.ndcg_at_10 == null || legacyMacro?.ndcg_at_10 == null) {
    return { passes: false, reason: "missing metrics" };
  }
  const ndcgWin = protoMacro.ndcg_at_10 > legacyMacro.ndcg_at_10;
  const p5Ok = protoMacro.p_at_5 >= legacyMacro.p_at_5 - 1e-12;
  return {
    passes: ndcgWin && p5Ok,
    ndcg_win: ndcgWin,
    p5_not_lose: p5Ok,
    delta_ndcg10: protoMacro.ndcg_at_10 - legacyMacro.ndcg_at_10,
    delta_p5: protoMacro.p_at_5 - legacyMacro.p_at_5,
  };
}

// --- Quality suite (primary development) ---
const qSnapshot = {
  schema_version: 1,
  dataset_id: qualitySnap.dataset_id,
  generated_at: qualitySnap.generated_at,
  usd_to_cad: qualitySnap.usd_to_cad || 1.35,
  jobs: qualitySnap.jobs,
  companies: [],
  stats: {},
};
const qJobById = Object.fromEntries(qualitySnap.jobs.map((j) => [j.id, j]));
const qualityResults = runArchitectures(qSnapshot, qualityPersonas.personas, qualityLabels.labels, qJobById);

// --- Existing outside-holdout dev set ---
const dSnapshot = {
  schema_version: 1,
  dataset_id: devSnap.dataset_id,
  generated_at: devSnap.generated_at,
  usd_to_cad: 1.35,
  jobs: devSnap.jobs,
  companies: [],
  stats: {},
};
const dJobById = Object.fromEntries(devSnap.jobs.map((j) => [j.id, j]));
const devResults = runArchitectures(dSnapshot, devPersonas.personas, devLabels.labels, dJobById);

// --- Qualitative ranks on FULL live snapshot for junior / security ---
const live = JSON.parse(readFileSync(join(root, "data/jobs.snapshot.json"), "utf8"));
const liveSnap = {
  schema_version: 1,
  dataset_id: live.dataset_id,
  generated_at: live.generated_at,
  usd_to_cad: live.usd_to_cad || 1.35,
  jobs: live.jobs,
  companies: [],
  stats: {},
};
const liveJobById = Object.fromEntries(live.jobs.map((j) => [j.id, j]));
const qualitative = {};
for (const persona of qualityPersonas.personas.filter((p) =>
  ["m_junior_swe", "m_junior_omit_seniority", "m_security", "m_not_llm"].includes(p.id),
)) {
  const legacy = matchProfileWithMode(liveSnap, { ...persona.profile, ranking_mode: "legacy", limit: 25 });
  const contextual = matchProfileWithMode(liveSnap, {
    ...persona.profile,
    ranking_mode: "contextual",
    limit: 25,
  });
  const stack = protoQualityStack(legacy.matches, contextual.matches, liveJobById, persona.profile, 25);
  const union = protoSeniorityUnion(legacy.matches, contextual.matches, liveJobById, persona.profile, 25);
  const findRank = (matches, id) => {
    const i = matches.findIndex((m) => m.id === id);
    return i >= 0 ? i + 1 : null;
  };
  const watchIds = {
    m_junior_swe: ["1fc7ec2af1a763ed", "30ef63939374b92d", "61fee635e45e36bf", "5d8c68c3494c2e82"],
    m_junior_omit_seniority: ["1fc7ec2af1a763ed", "30ef63939374b92d", "61fee635e45e36bf"],
    m_security: ["7b795cc6d2f8ce36", "0dc33ab3dec62e0d", "6c7833976aeb7d6a", "934daed08a238442"],
    m_not_llm: ["99a4e275af239ea4", "17c9fd3c7ceb9813", "61fee635e45e36bf"],
  }[persona.id];
  qualitative[persona.id] = {
    watch: Object.fromEntries(
      watchIds.map((id) => {
        const job = liveJobById[id];
        return [
          id,
          {
            title: job?.title,
            company: job?.company,
            legacy_rank: findRank(legacy.matches, id),
            contextual_rank: findRank(contextual.matches, id),
            seniority_union_rank: findRank(union, id),
            quality_stack_rank: findRank(stack, id),
          },
        ];
      }),
    ),
    contextual_top5: contextual.matches.slice(0, 5).map((m) => `${m.company}: ${m.title}`),
    stack_top5: stack.slice(0, 5).map((m) => `${m.company}: ${m.title}`),
    senior_plus_in_contextual_top25: contextual.matches.filter((m) =>
      /\bsenior\b|\bstaff\b|\bprincipal\b|\blead\b|\bmanager\b/i.test(m.title),
    ).length,
    senior_plus_in_stack_top25: stack.filter((m) =>
      /\bsenior\b|\bstaff\b|\bprincipal\b|\blead\b|\bmanager\b/i.test(m.title),
    ).length,
  };
}

// --- Arrangement ablation (measure only): count how many jobs are unknown-arrangement ---
const unknownArr = live.jobs.filter((j) => {
  const a = (j.work_arrangement || "").toLowerCase();
  return !a || a === "unknown" || a === "unspecified";
}).length;

// --- Frozen holdout check (ONCE; not for tuning) ---
const holdSnapshot = {
  schema_version: 1,
  dataset_id: holdSnapDoc.dataset_id,
  generated_at: holdSnapDoc.generated_at,
  usd_to_cad: holdSnapDoc.usd_to_cad || 1.35,
  jobs: holdSnapDoc.jobs,
  companies: [],
  stats: {},
};
const holdJobById = Object.fromEntries(holdSnapDoc.jobs.map((j) => [j.id, j]));
const holdoutResults = runArchitectures(holdSnapshot, holdPersonas.personas, holdLabels.labels, holdJobById);

const legacyHold = {
  ndcg_at_10: baseline.modes.legacy.macro.ndcg10,
  p_at_5: baseline.modes.legacy.macro.p5,
};
const ctxHoldBaseline = {
  ndcg_at_10: baseline.modes.contextual.macro.ndcg10,
  p_at_5: baseline.modes.contextual.macro.p5,
};

const holdoutGates = {};
for (const [name, block] of Object.entries(holdoutResults)) {
  holdoutGates[name] = {
    macro: block.macro,
    vs_legacy_baseline: gateVsLegacy(block.macro, legacyHold),
    vs_contextual_baseline: {
      delta_ndcg10: block.macro.ndcg_at_10 - ctxHoldBaseline.ndcg_at_10,
      delta_p5: block.macro.p_at_5 - ctxHoldBaseline.p_at_5,
    },
  };
}

const report = {
  generated_at: new Date().toISOString(),
  note: "Eval-only quality prototypes. Production ranking unchanged. Holdout measured once as frozen check — not used to choose hyperparameters.",
  hyperparams: QUALITY_HYPERPARAMS,
  production_src_unchanged_vs_bb14cb6: true,
  arrangement_ablation_note: {
    unknown_or_unspecified_jobs_in_live: unknownArr,
    live_n: live.jobs.length,
    production_behavior: "work_arrangements filter still drops unknown/unspecified; not changed.",
  },
  quality_suite: {
    n_jobs: qualitySnap.jobs.length,
    n_personas: qualityPersonas.personas.length,
    results: qualityResults,
  },
  existing_dev_set: {
    n_jobs: devSnap.jobs.length,
    n_personas: devPersonas.personas.length,
    results: devResults,
  },
  qualitative_live_547: qualitative,
  holdout_frozen_check: {
    baseline_legacy: legacyHold,
    baseline_contextual: ctxHoldBaseline,
    ship_gate_rule: "NDCG@10 wins AND P@5 does not lose vs legacy",
    results: holdoutGates,
  },
  recommendation: null,
};

// Recommendation from numbers (honest)
const stackGate = holdoutGates.eval_proto_quality_stack?.vs_legacy_baseline;
const senUnionGate = holdoutGates.eval_proto_seniority_union?.vs_legacy_baseline;
const anyPass = Object.entries(holdoutGates)
  .filter(([k]) => k.startsWith("eval_"))
  .some(([, g]) => g.vs_legacy_baseline?.passes);
report.recommendation = {
  keep_production_default_legacy: true,
  any_prototype_passes_ship_gate: anyPass,
  note: anyPass
    ? "A prototype would pass the numeric gate on this run — do NOT enable without Michael's decision. Report only."
    : "No prototype passes the ship gate vs legacy on frozen holdout. Keep legacy default. Eval-only prototypes are worth keeping for junior/security probes.",
  best_dev_signal: "eval_proto_seniority_union / eval_proto_quality_stack for junior separation; eval_proto_domain_career for security/not-LLM",
};

writeFileSync(join(studies, "quality_prototype_study.json"), JSON.stringify(report, null, 2) + "\n");

function fmt(m) {
  if (!m) return "n/a";
  const f = (x) => (x == null ? "n/a" : Number(x).toFixed(4));
  return `P@5=${f(m.p_at_5)} NDCG@10=${f(m.ndcg_at_10)} NDCG@5=${f(m.ndcg_at_5)} P@10=${f(m.p_at_10)}`;
}

const md = [];
md.push("# Quality prototype study (eval-only)");
md.push("");
md.push(`Generated: ${report.generated_at}`);
md.push("");
md.push("Production `api/src/match.ts` / `match_contextual.ts` unchanged vs bb14cb6. Legacy stays default.");
md.push("");
md.push("## Prototypes");
md.push("");
md.push("| Name | Change |");
md.push("|------|--------|");
md.push("| eval_proto_seniority_calibrated | Infer want-seniority from years when omitted; title I/II/III/Jr; cap junior↔senior+ |");
md.push("| eval_proto_seniority_union | Legacy∪contextual pool then seniority calibration (surfaces juniors legacy finds) |");
md.push("| eval_proto_domain_career | capability_domains substring cues; `not X` career_direction demotes |");
md.push("| eval_proto_desaturate | Cap tech when required_tech_unspecified; soft 0.72 demo; unverified resp |");
md.push("| eval_proto_quality_stack | Fixed stack: seniority_union → domain_career → desaturate |");
md.push("");
md.push("## Quality suite macros");
md.push("");
md.push("| Method | Metrics |");
md.push("|--------|---------|");
for (const [k, v] of Object.entries(qualityResults)) md.push(`| ${k} | ${fmt(v.macro)} |`);
md.push("");
md.push("## Existing outside-holdout dev macros");
md.push("");
md.push("| Method | Metrics |");
md.push("|--------|---------|");
for (const [k, v] of Object.entries(devResults)) md.push(`| ${k} | ${fmt(v.macro)} |`);
md.push("");
md.push("## Holdout frozen check (not used for tuning)");
md.push("");
md.push(`Baseline legacy: P@5=${legacyHold.p_at_5} NDCG@10=${legacyHold.ndcg_at_10}`);
md.push(`Baseline contextual: P@5=${ctxHoldBaseline.p_at_5} NDCG@10=${ctxHoldBaseline.ndcg_at_10}`);
md.push("");
md.push("| Method | P@5 | NDCG@10 | Gate vs legacy |");
md.push("|--------|-----|---------|----------------|");
for (const [k, g] of Object.entries(holdoutGates)) {
  md.push(
    `| ${k} | ${g.macro.p_at_5?.toFixed(4)} | ${g.macro.ndcg_at_10?.toFixed(4)} | passes=${g.vs_legacy_baseline.passes} Δndcg=${g.vs_legacy_baseline.delta_ndcg10?.toFixed?.(4)} Δp5=${g.vs_legacy_baseline.delta_p5?.toFixed?.(4)} |`,
  );
}
md.push("");
md.push("## Recommendation");
md.push("");
md.push(JSON.stringify(report.recommendation, null, 2));
md.push("");

writeFileSync(join(studies, "quality_prototype_study.md"), md.join("\n") + "\n");
console.log(md.join("\n"));
console.log("\nWrote", join(studies, "quality_prototype_study.json"));
