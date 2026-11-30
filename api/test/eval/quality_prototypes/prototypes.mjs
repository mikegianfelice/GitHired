/**
 * Eval-only quality prototypes for contextual ranker gaps (junior/seniority,
 * capability_domains, negative career_direction, score saturation).
 * Does NOT change production matchProfile / matchProfileContextual scoring.
 *
 * Hyperparameters are pre-declared before holdout measurement.
 */

import { seniorityFromTitle } from "../chatgpt_cases/prototypes.mjs";

export const QUALITY_HYPERPARAMS = {
  limit: 25,
  union_pool: 40,
  junior_vs_senior_cap: 0.2,
  senior_vs_junior_cap: 0.15,
  domain_miss_penalty: 0.12,
  domain_hit_boost: 0.08,
  neg_career_penalty: 0.18,
  tech_unspecified_cap: 0.78,
  demo_soft_midpoint: 0.62,
  unverified_resp_cap: 0.55,
};

function norm(s) {
  return String(s || "")
    .trim()
    .toLowerCase();
}

function sortMatches(scored) {
  return scored.sort((a, b) => {
    if (b.match_score !== a.match_score) return b.match_score - a.match_score;
    const ar = a.score_breakdown?.responsibility ?? 0;
    const br = b.score_breakdown?.responsibility ?? 0;
    if (br !== ar) return br - ar;
    return String(a.title || "").localeCompare(String(b.title || ""));
  });
}

function byId(matches) {
  return new Map(matches.map((m) => [m.id, m]));
}

function rescoreFromBreakdown(bd, modeTag) {
  const raw =
    0.3 * (bd.responsibility ?? 0.35) +
    0.25 * (bd.demonstrated_experience ?? 0.55) +
    0.15 * (bd.technical ?? 0.5) +
    0.1 * (bd.seniority ?? 0.55) +
    0.1 * (bd.career_direction ?? 0.55) +
    0.05 * (bd.compensation ?? 0.6) +
    0.05 * (bd.work_arrangement ?? 0.6);
  return {
    match_score: Math.min(95, Math.max(1, Math.round(Math.max(0, raw) * 100))),
    ranking_mode: modeTag,
  };
}

const SEN_ORDER = ["intern", "junior", "mid", "senior", "staff", "principal", "lead"];

/** Mirror legacy inferSeniorityFromYears (eval-only copy). */
export function inferSeniorityFromYears(years) {
  if (years == null || !Number.isFinite(years) || years < 0) return null;
  if (years < 2) return "junior";
  if (years < 5) return "mid";
  if (years < 8) return "senior";
  if (years < 12) return "staff";
  return "principal";
}

function effectiveWantSeniority(profile) {
  const explicit = norm(profile.seniority || "");
  if (explicit) return explicit;
  return inferSeniorityFromYears(profile.years_experience) || null;
}

function jobBand(job) {
  const fromField = norm(job.seniority || "");
  if (fromField) return fromField;
  return seniorityFromTitle(job.title || "") || null;
}

function seniorityComponent(want, got) {
  if (!want) return 0.55;
  if (!got) return 0.55;
  if (want === got) return 1;
  const a = SEN_ORDER.indexOf(want);
  const b = SEN_ORDER.indexOf(got);
  if (a < 0 || b < 0) return 0.45;
  const d = Math.abs(a - b);
  if (d === 1) return 0.7;
  if (d === 2) return 0.35;
  return 0.15;
}

/**
 * 1) Seniority calibration: infer want from years when seniority omitted;
 * parse title levels; hard-cap junior↔senior+ mismatches.
 * Operates on a provided match list (usually contextual).
 */
export function protoSeniorityCalibrated(matches, jobById, profile, limit = QUALITY_HYPERPARAMS.limit) {
  const want = effectiveWantSeniority(profile);
  const juniorWant = want === "junior" || want === "intern" || (profile.years_experience != null && profile.years_experience < 2);
  const seniorPlusWant = ["senior", "staff", "principal", "lead"].includes(want || "");

  const out = matches.map((m) => {
    const job = jobById[m.id] || {};
    const bd = { ...(m.score_breakdown || {}) };
    const got = jobBand(job);
    let sen = seniorityComponent(want, got);
    const title = job.title || m.title || "";

    if (juniorWant && (got === "senior" || got === "staff" || got === "principal" || got === "lead" || /\bsenior\b|\bstaff\b|\bprincipal\b|\blead\b/i.test(title))) {
      sen = Math.min(sen, QUALITY_HYPERPARAMS.junior_vs_senior_cap);
    }
    if (seniorPlusWant && (got === "junior" || got === "intern" || /\bjunior\b|\bjr\.?\b|\bentry[\s-]?level\b/i.test(title))) {
      sen = Math.min(sen, QUALITY_HYPERPARAMS.senior_vs_junior_cap);
    }
    bd.seniority = sen;
    bd.seniority_want = want;
    bd.seniority_got = got;
    const scored = rescoreFromBreakdown(bd, "eval_proto_seniority_calibrated");
    return { ...m, ...scored, score_breakdown: bd };
  });
  return sortMatches(out).slice(0, limit);
}

/**
 * 1b) Legacy∪contextual union then seniority calibration — surfaces junior jobs
 * that legacy finds but contextual buries outside top-25.
 */
export function protoSeniorityUnion(legacyMatches, contextualMatches, jobById, profile, limit = QUALITY_HYPERPARAMS.limit) {
  const pool = QUALITY_HYPERPARAMS.union_pool;
  const L = byId(legacyMatches.slice(0, pool));
  const C = byId(contextualMatches.slice(0, pool));
  const ids = new Set([...L.keys(), ...C.keys()]);
  const merged = [];
  for (const id of ids) {
    const cm = C.get(id);
    const lm = L.get(id);
    // Prefer contextual breakdown when present; else synthesize a soft legacy shell.
    if (cm) {
      merged.push({ ...cm });
    } else {
      const raw = Math.max(0, Math.min(1, (Number(lm.match_score) || 0) / 100));
      merged.push({
        ...lm,
        score_breakdown: {
          responsibility: 0.45,
          demonstrated_experience: 0.6,
          technical: 0.55,
          seniority: 0.55,
          career_direction: 0.55,
          compensation: 0.6,
          work_arrangement: 0.6,
          from_legacy_only: true,
        },
        ranking_confidence: 0.4,
        match_score: Math.min(95, Math.max(1, Math.round(raw * 100))),
      });
    }
  }
  return protoSeniorityCalibrated(merged, jobById, profile, limit).map((m) => ({
    ...m,
    ranking_mode: "eval_proto_seniority_union",
  }));
}

const DOMAIN_CUES = {
  security: /\b(?:security|appsec|application\s+security|infosec|cyber|product\s+security|code\s+security)\b/i,
  platform: /\b(?:platform\s+engineer|sre|devops|infrastructure)\b/i,
  data_engineering: /\b(?:data\s+engineer|data\s+platform|lakehouse|etl)\b/i,
  applied_ai: /\b(?:applied\s+ai|ai\s+engineer|agentic|rag|llm)\b/i,
  frontend: /\b(?:frontend|front[\s-]?end|react|ui\s+engineer)\b/i,
  backend: /\b(?:backend|back[\s-]?end|api\s+engineer)\b/i,
};

/**
 * 2) Domain + negative career_direction.
 * capability_domains beyond ontology: substring cues on title/excerpt/tech.
 * "not X" / "avoid X" in career_direction demotes matching jobs.
 * No people-management↔EM synonym.
 */
export function protoDomainCareer(matches, jobById, profile, limit = QUALITY_HYPERPARAMS.limit) {
  const domains = (profile.capability_domains || []).map(norm).filter(Boolean);
  const career = `${profile.career_direction || ""} ${profile.experience_summary || ""}`;
  const negatives = [];
  const negRe = /\b(?:not|avoid|no)\s+([a-z0-9][\w+.#-]{1,24})/gi;
  let m;
  while ((m = negRe.exec(career))) {
    negatives.push(norm(m[1]));
  }
  // Multi-word: "not LLM", "not people management" already partially captured;
  // also catch "not LLM-based" style via token.

  const out = matches.map((row) => {
    const job = jobById[row.id] || {};
    const bd = { ...(row.score_breakdown || {}) };
    const hay = `${job.title || ""} ${job.track || ""} ${(job.technologies || []).join(" ")} ${job.description_excerpt || ""}`;
    let careerScore = bd.career_direction ?? 0.55;
    let resp = bd.responsibility ?? 0.35;

    if (domains.length) {
      let hits = 0;
      let checked = 0;
      for (const d of domains) {
        const cue = DOMAIN_CUES[d] || new RegExp(`\\b${d.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/_/g, "[\\\\s_]+")}\\b`, "i");
        checked += 1;
        if (cue.test(hay)) hits += 1;
      }
      if (checked && hits === 0) {
        careerScore = Math.max(0.15, careerScore - QUALITY_HYPERPARAMS.domain_miss_penalty);
        resp = Math.max(0.2, resp - QUALITY_HYPERPARAMS.domain_miss_penalty * 0.5);
        bd.domain_miss = true;
      } else if (hits > 0) {
        careerScore = Math.min(1, careerScore + QUALITY_HYPERPARAMS.domain_hit_boost * Math.min(2, hits));
        bd.domain_hit_n = hits;
      }
    }

    for (const neg of negatives) {
      if (!neg || neg.length < 2) continue;
      const re = new RegExp(`\\b${neg.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i");
      if (re.test(hay) || re.test((job.technologies || []).join(" "))) {
        careerScore = Math.max(0.1, careerScore - QUALITY_HYPERPARAMS.neg_career_penalty);
        bd.neg_career_hit = neg;
      }
    }

    bd.career_direction = careerScore;
    bd.responsibility = resp;
    const scored = rescoreFromBreakdown(bd, "eval_proto_domain_career");
    return { ...row, ...scored, score_breakdown: bd };
  });
  return sortMatches(out).slice(0, limit);
}

/**
 * 3) Desaturate: mentioned-tech 1.0 ≠ verified coverage; 0.72 demo soft midpoint;
 * high resp with unverified responsibilities.
 */
export function protoDesaturate(matches, profile, limit = QUALITY_HYPERPARAMS.limit) {
  const structured =
    (profile.projects || []).some((p) => (p.outcomes || []).length || p.summary) ||
    (profile.experience || []).some((e) => (e.outcomes || []).length);

  const out = matches.map((m) => {
    const bd = { ...(m.score_breakdown || {}) };
    const unk = m.evidence?.unknown || [];
    if (unk.includes("required_tech_unspecified") && (bd.technical ?? 0) >= 0.95) {
      bd.technical_observed = bd.technical;
      bd.technical = Math.min(bd.technical, QUALITY_HYPERPARAMS.tech_unspecified_cap);
    }
    if (unk.includes("experience_requirement_unknown") && Math.abs((bd.demonstrated_experience ?? 0) - 0.72) < 0.02) {
      bd.demonstrated_experience = structured ? 0.8 : QUALITY_HYPERPARAMS.demo_soft_midpoint;
    }
    if (unk.includes("responsibilities_unverified") && (bd.responsibility ?? 0) >= 0.75) {
      bd.responsibility_theme_only = bd.responsibility;
      bd.responsibility = Math.min(bd.responsibility, QUALITY_HYPERPARAMS.unverified_resp_cap);
    }
    const scored = rescoreFromBreakdown(bd, "eval_proto_desaturate");
    return { ...m, ...scored, score_breakdown: bd };
  });
  return sortMatches(out).slice(0, limit);
}

/** Stack: union seniority → domain/career → desaturate (order fixed a priori). */
export function protoQualityStack(legacyMatches, contextualMatches, jobById, profile, limit = QUALITY_HYPERPARAMS.limit) {
  let cur = protoSeniorityUnion(legacyMatches, contextualMatches, jobById, profile, 100);
  cur = protoDomainCareer(cur, jobById, profile, 100);
  cur = protoDesaturate(cur, profile, limit);
  return cur.map((m) => ({ ...m, ranking_mode: "eval_proto_quality_stack" }));
}

/**
 * Ablation only: measure ranking if unspecified arrangements were kept.
 * Does not change production hard-filter — runner supplies a snapshot that
 * already includes unknown arrangements and a custom match path if needed.
 * Here we only tag the ranking_mode for reporting when given prefiltered matches.
 */
export function tagArrangementAblation(matches, limit = QUALITY_HYPERPARAMS.limit) {
  return matches.slice(0, limit).map((m) => ({
    ...m,
    ranking_mode: "eval_ablation_keep_unknown_arrangement",
  }));
}

export const QUALITY_PROTOTYPE_NAMES = [
  "legacy",
  "contextual",
  "eval_proto_seniority_calibrated",
  "eval_proto_seniority_union",
  "eval_proto_domain_career",
  "eval_proto_desaturate",
  "eval_proto_quality_stack",
];
