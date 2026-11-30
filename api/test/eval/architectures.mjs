/**
 * Eval-only ranking architectures. Does NOT change production matchProfile /
 * matchProfileContextual scoring. Used by run_architecture_study.mjs only.
 */

/** Normalize match_score (1–95-ish) to 0–1 for blending. */
function normScore(m) {
  const s = Number(m.match_score) || 0;
  return Math.max(0, Math.min(1, s / 100));
}

function byId(matches) {
  return new Map(matches.map((m) => [m.id, m]));
}

function rankIndex(matches) {
  const map = new Map();
  matches.forEach((m, i) => map.set(m.id, i + 1));
  return map;
}

function sortMatches(scored) {
  return scored.sort((a, b) => {
    if (b.match_score !== a.match_score) return b.match_score - a.match_score;
    return String(a.title || "").localeCompare(String(b.title || ""));
  });
}

/**
 * Pre-declared hyperparameters (chosen before holdout evaluation).
 * Lightly checked on the separate DEV set; not optimized on holdout labels.
 */
export const PREDECLARED_HYPERPARAMS = {
  blend_legacy_weight: 0.42,
  rrf_k: 60,
  confidence_midpoint: 0.55,
  confidence_legacy_floor: 0.35,
  union_pool: 30,
  evidence_unknown_penalty: 0.07,
  evidence_gap_penalty: 0.1,
  evidence_unverified_resp_penalty: 0.06,
  limit: 25,
};

/**
 * Calibrated weighted blend of legacy + contextual scores on the ID union.
 * alpha = weight on legacy (higher → more legacy-like P@5).
 */
export function calibratedBlend(legacyMatches, contextualMatches, alpha = PREDECLARED_HYPERPARAMS.blend_legacy_weight, limit = 25) {
  const L = byId(legacyMatches);
  const C = byId(contextualMatches);
  const ids = new Set([...L.keys(), ...C.keys()]);
  const out = [];
  for (const id of ids) {
    const lm = L.get(id);
    const cm = C.get(id);
    const ls = lm ? normScore(lm) : 0;
    const cs = cm ? normScore(cm) : 0;
    const presentBoth = Boolean(lm && cm);
    const a = presentBoth ? alpha : lm ? 1 : 0;
    const raw = a * ls + (1 - a) * cs;
    const base = cm || lm;
    out.push({
      ...base,
      match_score: Math.min(95, Math.max(1, Math.round(raw * 100))),
      ranking_mode: "eval_calibrated_blend",
      score_breakdown: {
        ...(cm?.score_breakdown || {}),
        blend_legacy: Math.round(ls * 100) / 100,
        blend_contextual: Math.round(cs * 100) / 100,
        blend_alpha_legacy: a,
      },
    });
  }
  return sortMatches(out).slice(0, limit);
}

/** Reciprocal Rank Fusion of two ranked lists. */
export function reciprocalRankFusion(legacyMatches, contextualMatches, k = PREDECLARED_HYPERPARAMS.rrf_k, limit = 25) {
  const L = rankIndex(legacyMatches);
  const C = rankIndex(contextualMatches);
  const by = new Map([...byId(legacyMatches), ...byId(contextualMatches)]);
  const ids = new Set([...L.keys(), ...C.keys()]);
  const scored = [];
  for (const id of ids) {
    const rrf = (L.has(id) ? 1 / (k + L.get(id)) : 0) + (C.has(id) ? 1 / (k + C.get(id)) : 0);
    const base = by.get(id);
    scored.push({
      ...base,
      match_score: Math.min(95, Math.max(1, Math.round(rrf * 10000))),
      ranking_mode: "eval_rrf",
      score_breakdown: {
        ...(base.score_breakdown || {}),
        rrf,
        legacy_rank: L.get(id) ?? null,
        contextual_rank: C.get(id) ?? null,
      },
    });
  }
  return sortMatches(scored).slice(0, limit);
}

/**
 * Confidence-adaptive blend: when contextual ranking_confidence is high, trust
 * contextual more; when low/missing, lean legacy.
 */
export function confidenceAdaptiveBlend(
  legacyMatches,
  contextualMatches,
  {
    midpoint = PREDECLARED_HYPERPARAMS.confidence_midpoint,
    legacyFloor = PREDECLARED_HYPERPARAMS.confidence_legacy_floor,
    limit = 25,
  } = {},
) {
  const L = byId(legacyMatches);
  const C = byId(contextualMatches);
  const ids = new Set([...L.keys(), ...C.keys()]);
  const out = [];
  for (const id of ids) {
    const lm = L.get(id);
    const cm = C.get(id);
    const ls = lm ? normScore(lm) : 0;
    const cs = cm ? normScore(cm) : 0;
    let conf = cm?.ranking_confidence;
    if (conf == null || !Number.isFinite(conf)) conf = 0.4;
    // Map confidence → contextual weight in [0, 1-legacyFloor]
    const ctxW = Math.max(0, Math.min(1 - legacyFloor, (conf - midpoint + 0.5) * (1 - legacyFloor)));
    const legW = 1 - ctxW;
    const raw = legW * (lm ? ls : cs * 0.5) + ctxW * (cm ? cs : ls * 0.5);
    const base = cm || lm;
    out.push({
      ...base,
      match_score: Math.min(95, Math.max(1, Math.round(raw * 100))),
      ranking_mode: "eval_confidence_adaptive",
      score_breakdown: {
        ...(cm?.score_breakdown || {}),
        adaptive_legacy_w: Math.round(legW * 100) / 100,
        adaptive_ctx_w: Math.round(ctxW * 100) / 100,
        adaptive_conf: conf,
      },
    });
  }
  return sortMatches(out).slice(0, limit);
}

/**
 * Retrieval union: take top-N from legacy and contextual, then rerank with
 * contextual score when present else legacy (eval-only).
 */
export function unionRerank(
  legacyMatches,
  contextualMatches,
  pool = PREDECLARED_HYPERPARAMS.union_pool,
  limit = 25,
) {
  const L = byId(legacyMatches.slice(0, pool));
  const C = byId(contextualMatches.slice(0, pool));
  const ids = new Set([...L.keys(), ...C.keys()]);
  const out = [];
  for (const id of ids) {
    const lm = L.get(id);
    const cm = C.get(id);
    // Prefer contextual score for rerank when available; slight legacy tie-break.
    const raw = cm ? normScore(cm) * 0.85 + (lm ? normScore(lm) * 0.15 : 0) : normScore(lm) * 0.7;
    const base = cm || lm;
    out.push({
      ...base,
      match_score: Math.min(95, Math.max(1, Math.round(raw * 100))),
      ranking_mode: "eval_union_rerank",
      score_breakdown: {
        ...(cm?.score_breakdown || {}),
        union_from_legacy: Boolean(lm),
        union_from_contextual: Boolean(cm),
      },
    });
  }
  return sortMatches(out).slice(0, limit);
}

/**
 * Evidence-aware penalties on contextual results for *confirmed* gaps / thin
 * evidence. Unknown midpoints are not treated as gaps; instead low-evidence
 * rows get an explicit confidence haircut (eval-only).
 */
export function evidenceAwarePenalty(
  contextualMatches,
  {
    unknownPenalty = PREDECLARED_HYPERPARAMS.evidence_unknown_penalty,
    gapPenalty = PREDECLARED_HYPERPARAMS.evidence_gap_penalty,
    unverifiedRespPenalty = PREDECLARED_HYPERPARAMS.evidence_unverified_resp_penalty,
    limit = 25,
  } = {},
) {
  const out = contextualMatches.map((m) => {
    let raw = normScore(m);
    const unk = m.evidence?.unknown || [];
    const gaps = m.gaps || [];
    const neg = m.evidence?.negative || [];
    // Confirmed qualification gaps only (job-required tech not in profile).
    const confirmedGaps = gaps.filter((g) => /job-required technology not evidenced/i.test(g));
    if (confirmedGaps.length) raw -= gapPenalty * Math.min(3, confirmedGaps.length);
    if (unk.includes("responsibilities_unverified")) raw -= unverifiedRespPenalty;
    // Many unknowns → haircut ranking confidence signal (do not invent certainty).
    if (unk.length >= 2) raw -= unknownPenalty * (unk.length - 1);
    if (neg.some((n) => /mismatch|people_manager|generic_platform|without_fde/i.test(n))) {
      raw -= 0.05;
    }
    // Cap when breakdown shows thin responsibility + soft demonstrated midpoints.
    const bd = m.score_breakdown || {};
    const thin =
      (bd.responsibility != null && bd.responsibility <= 0.4) &&
      (bd.demonstrated_experience != null && bd.demonstrated_experience <= 0.6);
    if (thin) raw -= 0.05;
    return {
      ...m,
      match_score: Math.min(95, Math.max(1, Math.round(Math.max(0, raw) * 100))),
      ranking_mode: "eval_evidence_penalty",
      ranking_confidence: Math.max(
        0.15,
        Math.min(0.92, (m.ranking_confidence ?? 0.5) - 0.05 * unk.length - 0.08 * confirmedGaps.length),
      ),
      score_breakdown: {
        ...bd,
        evidence_penalty_applied: true,
        confirmed_gap_n: confirmedGaps.length,
        unknown_n: unk.length,
      },
    };
  });
  return sortMatches(out).slice(0, limit);
}

/** Eval-only: replace unknown midpoints with lower cautious scores (diagnostic). */
export function unknownCautiousRerank(contextualMatches, limit = 25) {
  const out = contextualMatches.map((m) => {
    const bd = { ...(m.score_breakdown || {}) };
    let raw =
      0.3 * (bd.responsibility ?? 0.35) +
      0.25 * (bd.demonstrated_experience ?? 0.55) +
      0.15 * (bd.technical ?? 0.5) +
      0.1 * (bd.seniority ?? 0.55) +
      0.1 * (bd.career_direction ?? 0.55) +
      0.05 * (bd.compensation ?? 0.6) +
      0.05 * (bd.work_arrangement ?? 0.6);
    const unk = m.evidence?.unknown || [];
    // When demonstrated/career/seniority look like soft midpoints AND unknown flags exist, pull down.
    if (unk.includes("experience_requirement_unknown") && (bd.demonstrated_experience ?? 0) >= 0.7) {
      // Soft seniority_soft / years_unknown paths often land ~0.72 — treat as less certain.
      raw -= 0.04;
    }
    if (unk.includes("responsibilities_unverified")) {
      raw = Math.min(raw, raw - 0.05);
      if ((bd.responsibility ?? 0) > 0.55) {
        // High responsibility without verified snippets is suspicious — haircut.
        raw -= 0.06;
      }
    }
    return {
      ...m,
      match_score: Math.min(95, Math.max(1, Math.round(Math.max(0, raw) * 100))),
      ranking_mode: "eval_unknown_cautious",
      ranking_confidence: Math.max(0.15, Math.min(0.85, (m.ranking_confidence ?? 0.5) - 0.04 * unk.length)),
    };
  });
  return sortMatches(out).slice(0, limit);
}
