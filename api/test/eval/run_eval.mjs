#!/usr/bin/env node
/**
 * Phase 7 ranking eval: legacy vs contextual on frozen snapshot + curated labels.
 * Usage (from api/): node test/eval/run_eval.mjs [--mode=both|legacy|contextual]
 */
import { spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
  duplicateRate,
  eligibilityViolationRate,
  explanationAccuracy,
  explanationHasHireProbabilityClaim,
  ndcgAt,
  pairwiseAccuracy,
  percentile,
  precisionAt,
  recallAt,
  unsupportedClaimRate,
} from "./metrics.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "../..");
const fixtures = join(root, "test/fixtures");
const outDir = join(root, "test/eval/out");
mkdirSync(outDir, { recursive: true });

const modeArg = (process.argv.find((a) => a.startsWith("--mode=")) || "--mode=both").split("=")[1];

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

const snapshot = {
  schema_version: snapDoc.schema_version || 1,
  dataset_id: snapDoc.dataset_id,
  generated_at: snapDoc.generated_at,
  usd_to_cad: snapDoc.usd_to_cad || 1.35,
  jobs: snapDoc.jobs,
  companies: [],
  stats: {},
};

const KEY_PERSONAS = [
  "audit_ontario_de_ai",
  "applied_ai",
  "research_ml",
  "forward_deployed",
  "senior_data_engineer",
];

function labelsFor(personaId) {
  const rows = labelsDoc.labels.filter((l) => l.persona_id === personaId);
  const map = new Map();
  const ineligible = new Set();
  for (const r of rows) {
    map.set(r.job_id, r.relevance);
    if (r.eligibility === "ineligible") ineligible.add(r.job_id);
  }
  return { map, ineligible };
}

function pairsFor(personaId) {
  return (labelsDoc.pairwise_preferences || []).filter((p) => p.persona_id === personaId);
}

function checksFor(personaId) {
  return (labelsDoc.explanation_checks || []).filter((c) => c.persona_id === personaId);
}

function runMode(rankingMode) {
  const perPersona = [];
  const latencies = [];
  for (const persona of personasDoc.personas) {
    const input = { ...persona.profile, ranking_mode: rankingMode === "legacy" ? "legacy" : rankingMode };
    const t0 = performance.now();
    const result = matchProfileWithMode(snapshot, input);
    latencies.push(performance.now() - t0);
    const rankedIds = result.matches.map((m) => m.id);
    const { map, ineligible } = labelsFor(persona.id);
    const labeledIds = [...map.keys()];
    const hasLabels = labeledIds.length >= 3;
    const matchesById = new Map(result.matches.map((m) => [m.id, m]));
    // Explanation checks target contextual evidence fields; skip for legacy.
    const explain =
      rankingMode === "legacy"
        ? { pass: 0, total: 0, rate: null, failed: [] }
        : explanationAccuracy(matchesById, checksFor(persona.id));
    const row = {
      persona_id: persona.id,
      category: persona.category,
      n_returned: result.matches.length,
      n_labels: labeledIds.length,
      ndcg10: hasLabels ? ndcgAt(rankedIds, map, 10) : null,
      p5: hasLabels ? precisionAt(rankedIds, map, 5, 2) : null,
      p10: hasLabels ? precisionAt(rankedIds, map, 10, 2) : null,
      recall50: hasLabels ? recallAt(rankedIds, map, 50, 2) : null,
      pairwise: pairwiseAccuracy(rankedIds, pairsFor(persona.id)),
      eligibility_violation_rate: eligibilityViolationRate(result.matches, ineligible),
      duplicate_rate: duplicateRate(result.matches),
      unsupported_claim_rate: unsupportedClaimRate(result.matches),
      hire_probability_claim_rate: explanationHasHireProbabilityClaim(result.matches),
      explanation_accuracy: explain.rate,
      explanation_failed: explain.failed,
      top5: result.matches.slice(0, 5).map((m) => ({
        id: m.id,
        score: m.match_score,
        title: m.title,
        company: m.company,
        responsibility: m.score_breakdown?.responsibility ?? null,
      })),
    };
    perPersona.push(row);
  }
  const avg = (key) => {
    const xs = perPersona.map((r) => r[key]).filter((x) => x != null && Number.isFinite(x));
    return xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null;
  };
  const sortedLat = [...latencies].sort((a, b) => a - b);
  const explainChecks = labelsDoc.explanation_checks || [];
  let ePass = 0;
  let eTotal = 0;
  for (const persona of personasDoc.personas) {
    const checks = checksFor(persona.id);
    if (!checks.length) continue;
    const row = perPersona.find((r) => r.persona_id === persona.id);
    if (!row || row.explanation_accuracy == null) continue;
    eTotal += checks.length;
    ePass += Math.round(row.explanation_accuracy * checks.length);
  }
  return {
    ranking_mode: rankingMode,
    dataset_id: snapshot.dataset_id,
    n_personas: personasDoc.personas.length,
    n_jobs: snapshot.jobs.length,
    macro: {
      ndcg10: avg("ndcg10"),
      p5: avg("p5"),
      p10: avg("p10"),
      recall50: avg("recall50"),
      pairwise: avg("pairwise"),
      eligibility_violation_rate: avg("eligibility_violation_rate"),
      duplicate_rate: avg("duplicate_rate"),
      unsupported_claim_rate: avg("unsupported_claim_rate"),
      hire_probability_claim_rate: avg("hire_probability_claim_rate"),
      explanation_accuracy: eTotal ? ePass / eTotal : null,
    },
    latency_ms: {
      n: latencies.length,
      p50: percentile(sortedLat, 50),
      p95: percentile(sortedLat, 95),
      mean: latencies.reduce((a, b) => a + b, 0) / latencies.length,
    },
    key_personas: Object.fromEntries(
      KEY_PERSONAS.map((id) => {
        const row = perPersona.find((r) => r.persona_id === id);
        return [id, row || null];
      }),
    ),
    per_persona: perPersona,
    explanation_checks_n: explainChecks.length,
  };
}

const modes =
  modeArg === "both" ? ["legacy", "contextual"] : modeArg === "deep" ? ["deep"] : [modeArg];

const report = {
  generated_at: new Date().toISOString(),
  labeling_method: labelsDoc.labeling_method,
  modes: {},
};
for (const m of modes) {
  report.modes[m] = runMode(m === "fast" ? "contextual" : m);
}

const legacyMacro = report.modes.legacy?.macro;
const contextualMacro = report.modes.contextual?.macro;
if (legacyMacro && contextualMacro) {
  const ndcgWin = contextualMacro.ndcg10 > legacyMacro.ndcg10;
  const p5Ok = contextualMacro.p5 >= legacyMacro.p5;
  report.ship_gate = {
    contextual_default_allowed: false,
    rule: "Enable contextual default only if NDCG@10 wins AND P@5 does not lose vs legacy on this labeled set.",
    legacy_ndcg10: legacyMacro.ndcg10,
    contextual_ndcg10: contextualMacro.ndcg10,
    legacy_p5: legacyMacro.p5,
    contextual_p5: contextualMacro.p5,
    passes: Boolean(ndcgWin && p5Ok),
  };
  report.dataset_id = snapDoc.dataset_id;
  report.n_personas = personasDoc.personas.length;
  report.n_jobs = snapDoc.jobs.length;
  report.note = "Computed via node test/eval/run_eval.mjs --mode=both.";
}

const outPath = join(outDir, "eval_report.json");
writeFileSync(outPath, JSON.stringify(report, null, 2));

function fmt(x) {
  return x == null || !Number.isFinite(x) ? "n/a" : x.toFixed(4);
}

console.log(`Eval report → ${outPath}`);
for (const [mode, block] of Object.entries(report.modes)) {
  console.log(`\n=== ${mode} ===`);
  console.log(
    `NDCG@10=${fmt(block.macro.ndcg10)} P@5=${fmt(block.macro.p5)} P@10=${fmt(block.macro.p10)} Recall@50=${fmt(block.macro.recall50)} pairwise=${fmt(block.macro.pairwise)} explain_acc=${fmt(block.macro.explanation_accuracy)}`,
  );
  console.log(
    `elig_viol=${fmt(block.macro.eligibility_violation_rate)} dup=${fmt(block.macro.duplicate_rate)} unsupported_claims=${fmt(block.macro.unsupported_claim_rate)} hire_prob_claims=${fmt(block.macro.hire_probability_claim_rate)}`,
  );
  console.log(
    `latency_ms p50=${block.latency_ms.p50?.toFixed(2)} p95=${block.latency_ms.p95?.toFixed(2)} (n=${block.latency_ms.n} local CPU)`,
  );
  console.log("key personas:");
  for (const id of KEY_PERSONAS) {
    const row = block.key_personas[id];
    if (!row) continue;
    console.log(
      `  ${id}: NDCG@10=${fmt(row.ndcg10)} P@5=${fmt(row.p5)} pairwise=${fmt(row.pairwise)} explain=${fmt(row.explanation_accuracy)}`,
    );
    if (row.explanation_failed?.length) {
      console.log(`    explain_failed: ${JSON.stringify(row.explanation_failed)}`);
    }
    if (id === "audit_ontario_de_ai" || id === "research_ml") {
      console.log(
        `    top5: ${row.top5.map((t) => `${t.company}:${t.score}`).join(" | ")}`,
      );
    }
  }
}
