/**
 * Eval-only ranking prototypes for the ChatGPT-case suite.
 * Does NOT change production matchProfile / matchProfileContextual scoring.
 *
 * These re-rank an already-scored contextual (or legacy) shortlist using
 * job fields from the suite snapshot. Unknown stays unknown — missing
 * information is never treated as a confirmed deficiency.
 */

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

function isPeopleManagerTitle(title) {
  const t = norm(title);
  if (
    /\b(?:engineering\s+manager|engineering\s+director|director of engineering|head of engineering|vp engineering|vice president)\b/.test(
      t,
    )
  ) {
    return true;
  }
  if (
    /\b(?:manager|director|head of|vp\b|vice president)\b/.test(t) &&
    /\b(?:ai|ml|data|platform|software|engineering)\b/.test(t)
  ) {
    if (/\bproduct manager\b|\bprogram manager\b|\btechnical program\b|\bproject manager\b/.test(t)) return false;
    return /\bmanager\b|\bdirector\b|\bhead of\b|\bvp\b/.test(t);
  }
  return false;
}

/** Technical leadership titles (Staff/Principal/Lead IC) — not people managers. */
function isTechnicalLeadershipTitle(title) {
  const t = norm(title);
  if (isPeopleManagerTitle(title)) return false;
  return /\b(?:principal|staff|distinguished|fellow)\b/.test(t) || /\blead\b/.test(t);
}

/**
 * Parse experience/ownership band from title when job.seniority is null/weak.
 * Returns a normalized band comparable to job.seniority values.
 */
export function seniorityFromTitle(title) {
  const t = norm(title);
  if (/\b(?:intern|internship)\b/.test(t)) return "intern";
  if (/\b(?:junior|jr\.?|entry[\s-]?level)\b/.test(t)) return "junior";
  if (/\b(?:engineering\s+manager|director|head of|vp\b)\b/.test(t)) return "lead";
  if (/\b(?:principal|distinguished|fellow)\b/.test(t)) return "principal";
  if (/\bstaff\b/.test(t)) return "staff";
  // Numbered SWE levels: I < II < III; also 3/4/5/6 style.
  if (/\b(?:software\s+engineer|engineer|developer)\s+i\b(?!\s*[ivx])|\blevel\s*1\b|\bL1\b/i.test(title)) {
    return "junior";
  }
  if (/\b(?:iii|3)\b/.test(t) && /\b(?:engineer|developer)\b/.test(t)) return "senior";
  if (/\b(?:ii|2)\b/.test(t) && /\b(?:engineer|developer)\b/.test(t)) return "senior";
  if (/\b(?:software\s+engineer|engineer)\s+[456]\b|\blevel\s*[456]\b|\bL[456]\b/i.test(title)) {
    return "staff";
  }
  if (/\bsenior\b|\bsr\.?\b/.test(t)) return "senior";
  if (/\bmid[\s-]?level\b|\bintermediate\b/.test(t)) return "mid";
  return null;
}

const SEN_ORDER = ["intern", "junior", "mid", "senior", "staff", "principal", "lead"];

function seniorityDistance(want, got) {
  const a = SEN_ORDER.indexOf(want);
  const b = SEN_ORDER.indexOf(got);
  if (a < 0 || b < 0) return null;
  return Math.abs(a - b);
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

/**
 * 1) Management vs IC: always demote people-manager titles for IC intent,
 * even when profile.seniority is omitted. Technical leadership is not demoted.
 */
export function protoMgmtIcAlignment(matches, jobById, profile, limit = 25) {
  const wantsMgr = (profile.preferred_roles || []).some((r) =>
    /\b(?:manager|director|head of|vp\b|vice president)\b/i.test(r),
  );
  const icIntent =
    !wantsMgr ||
    /not\s+people\s+management|hands-?on|individual\s+contributor|\bIC\b/i.test(
      `${profile.career_direction || ""} ${profile.experience_summary || ""}`,
    ) ||
    (profile.exclusions || []).some((e) => /people\s+management|engineering\s+manager/i.test(e));

  const out = matches.map((m) => {
    const bd = { ...(m.score_breakdown || {}) };
    const title = jobById[m.id]?.title || m.title || "";
    let rawMult = 1;
    const neg = [...(m.evidence?.negative || [])];
    if (icIntent && isPeopleManagerTitle(title) && !isTechnicalLeadershipTitle(title)) {
      bd.seniority = Math.min(bd.seniority ?? 0.55, 0.12);
      rawMult = 0.55;
      if (!neg.includes("people_manager_vs_ic")) neg.push("people_manager_vs_ic");
    }
    const scored = rescoreFromBreakdown(bd, "eval_proto_mgmt_ic");
    let score = scored.match_score;
    if (rawMult < 1) score = Math.min(score, Math.round(score * rawMult), 58);
    return {
      ...m,
      match_score: score,
      score_breakdown: bd,
      ranking_mode: "eval_proto_mgmt_ic",
      evidence: { ...(m.evidence || {}), negative: neg },
    };
  });
  return sortMatches(out).slice(0, limit);
}

/**
 * 3) Seniority calibration including numbered levels from titles.
 */
export function protoSeniorityLevels(matches, jobById, profile, limit = 25) {
  const want = norm(profile.seniority || "") || "senior";
  const out = matches.map((m) => {
    const job = jobById[m.id] || {};
    const bd = { ...(m.score_breakdown || {}) };
    const fromField = norm(job.seniority || "");
    const fromTitle = seniorityFromTitle(job.title || m.title || "");
    const got = fromField || fromTitle || "";
    let sen = bd.seniority ?? 0.55;
    if (want && got) {
      if (want === got) sen = 1;
      else {
        const d = seniorityDistance(want, got);
        if (d === 0) sen = 1;
        else if (d === 1) sen = 0.7;
        else if (d === 2) sen = 0.35;
        else if (d != null) sen = 0.15;
      }
      // Extra haircut: seeking senior vs Engineer I / junior title.
      if (["senior", "staff", "principal"].includes(want) && (got === "junior" || got === "intern")) {
        sen = Math.min(sen, 0.12);
      }
      // Principal/staff ownership stretch for ~5y senior seeker.
      const years = profile.years_experience;
      if (
        years != null &&
        years <= 6 &&
        want === "senior" &&
        (got === "principal" || got === "staff") &&
        /own(?:ership|er)?|multi[\s-]?year|company critical/i.test(
          `${job.title || ""} ${job.description_excerpt || ""}`,
        )
      ) {
        sen = Math.min(sen, 0.25);
      }
    }
    bd.seniority = sen;
    const scored = rescoreFromBreakdown(bd, "eval_proto_seniority_levels");
    return { ...m, ...scored, score_breakdown: bd };
  });
  return sortMatches(out).slice(0, limit);
}

/**
 * 2+4) Confidence-adaptive + tech saturation:
 * - High responsibility with responsibilities_unverified → haircut (not unknown-as-fail).
 * - required_tech_unspecified → cap technical below verified requirement coverage.
 * - Unknown flags do not invent deficiencies; they only reduce certainty weight.
 */
export function protoConfidenceTech(matches, limit = 25) {
  const out = matches.map((m) => {
    const bd = { ...(m.score_breakdown || {}) };
    const unk = m.evidence?.unknown || [];
    let tech = bd.technical ?? 0.5;
    if (unk.includes("required_tech_unspecified") && tech >= 0.95) {
      // Observed mention overlap ≠ verified requirement coverage.
      tech = Math.min(tech, 0.78);
      bd.technical_observed_overlap = bd.technical;
      bd.technical = tech;
    }
    let resp = bd.responsibility ?? 0.35;
    if (unk.includes("responsibilities_unverified") && resp >= 0.75) {
      resp = Math.min(resp, 0.55);
      bd.responsibility_theme_only = bd.responsibility;
      bd.responsibility = resp;
    }
    const scored = rescoreFromBreakdown(bd, "eval_proto_confidence_tech");
    // Confidence: unknowns reduce confidence, not the “truth” of missing skills.
    const conf = Math.max(
      0.15,
      Math.min(0.92, (m.ranking_confidence ?? 0.5) - 0.04 * unk.length),
    );
    return {
      ...m,
      ...scored,
      score_breakdown: bd,
      ranking_confidence: Math.round(conf * 100) / 100,
    };
  });
  return sortMatches(out).slice(0, limit);
}

/**
 * 5) Demonstrated experience: if projects/outcomes exist, allow a modest boost
 * above the generic 0.72 seniority_soft midpoint; if only years+unknown JD years,
 * treat 0.72 as soft (slightly lower) so structured evidence can matter.
 */
export function protoDemonstratedEvidence(matches, profile, limit = 25) {
  const hasProjects = (profile.projects || []).some(
    (p) => (p.outcomes || []).length || (p.technologies || []).length || p.summary,
  );
  const hasOutcomes = (profile.experience || []).some((e) => (e.outcomes || []).length);
  const structured = hasProjects || hasOutcomes;
  const out = matches.map((m) => {
    const bd = { ...(m.score_breakdown || {}) };
    const unk = m.evidence?.unknown || [];
    let demo = bd.demonstrated_experience ?? 0.55;
    if (unk.includes("experience_requirement_unknown") && Math.abs(demo - 0.72) < 0.02) {
      demo = structured ? 0.8 : 0.62;
      bd.demonstrated_experience = demo;
      bd.demonstrated_basis = structured ? "structured_projects_or_outcomes" : "years_soft_midpoint";
    }
    const scored = rescoreFromBreakdown(bd, "eval_proto_demonstrated");
    return { ...m, ...scored, score_breakdown: bd };
  });
  return sortMatches(out).slice(0, limit);
}

/**
 * 6) Applied AI vs traditional ML from title alone:
 * If negative research_ml_mismatch and job has no JD research cues (title-only theme)
 * but has applied/LLM stack mentions, remove the mismatch haircut.
 */
export function protoAppliedAiTitleRescue(matches, jobById, limit = 25) {
  const out = matches.map((m) => {
    const job = jobById[m.id] || {};
    const neg = [...(m.evidence?.negative || [])];
    const bd = { ...(m.score_breakdown || {}) };
    const title = job.title || m.title || "";
    const excerpt = job.description_excerpt || "";
    const researchJd =
      /\btrain(?:ing)?\s+models?\b|\bmodel\s+training\b|\bpublications?\b|\bphd\b|\bdeep\s+learning\b/.test(
        excerpt,
      );
    const appliedStack = (job.technologies || []).some((t) =>
      /^(llm|rag|mcp|langchain|langgraph|agents?)$/i.test(String(t)),
    );
    const titleOnlyMl = /\bai\s*\/\s*ml\b|\bml\s+engineer\b|\bmachine\s+learning\b/i.test(title);
    if (neg.includes("research_ml_mismatch") && titleOnlyMl && !researchJd && appliedStack) {
      const idx = neg.indexOf("research_ml_mismatch");
      neg.splice(idx, 1);
      // Restore a neutral responsibility floor instead of mismatch floor (~0.19).
      if ((bd.responsibility ?? 0) <= 0.25) {
        bd.responsibility = 0.55;
        bd.career_direction = Math.max(bd.career_direction ?? 0.5, 0.55);
      }
      bd.applied_ai_title_rescue = true;
    }
    const scored = rescoreFromBreakdown(bd, "eval_proto_applied_ai_rescue");
    return {
      ...m,
      ...scored,
      score_breakdown: bd,
      evidence: { ...(m.evidence || {}), negative: neg },
    };
  });
  return sortMatches(out).slice(0, limit);
}

/**
 * Combined prototype stack (order fixed a priori — not tuned on holdout).
 */
export function protoCombined(matches, jobById, profile, limit = 25) {
  let cur = matches;
  cur = protoMgmtIcAlignment(cur, jobById, profile, 100);
  cur = protoSeniorityLevels(cur, jobById, profile, 100);
  cur = protoConfidenceTech(cur, 100);
  cur = protoDemonstratedEvidence(cur, profile, 100);
  cur = protoAppliedAiTitleRescue(cur, jobById, 100);
  return sortMatches(
    cur.map((m) => ({ ...m, ranking_mode: "eval_proto_combined" })),
  ).slice(0, limit);
}

export const PROTOTYPE_NAMES = [
  "contextual",
  "legacy",
  "fast",
  "deep",
  "eval_proto_mgmt_ic",
  "eval_proto_seniority_levels",
  "eval_proto_confidence_tech",
  "eval_proto_demonstrated",
  "eval_proto_applied_ai_rescue",
  "eval_proto_combined",
];
