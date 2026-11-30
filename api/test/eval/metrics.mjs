/** Ranking metrics for the Phase 7 eval harness. */

export function dcg(rels) {
  let s = 0;
  for (let i = 0; i < rels.length; i++) {
    const r = Number(rels[i]) || 0;
    s += (Math.pow(2, r) - 1) / Math.log2(i + 2);
  }
  return s;
}

export function ndcgAt(rankedIds, labelMap, k) {
  const gains = rankedIds.slice(0, k).map((id) => labelMap.get(id) ?? 0);
  const ideal = [...labelMap.values()].sort((a, b) => b - a).slice(0, k);
  const idcg = dcg(ideal);
  if (idcg <= 0) return null;
  return dcg(gains) / idcg;
}

export function precisionAt(rankedIds, labelMap, k, relevantMin = 2) {
  const top = rankedIds.slice(0, k);
  if (!top.length) return 0;
  const hits = top.filter((id) => (labelMap.get(id) ?? 0) >= relevantMin).length;
  return hits / top.length;
}

export function recallAt(rankedIds, labelMap, k, relevantMin = 2) {
  const relevant = [...labelMap.entries()].filter(([, r]) => r >= relevantMin).map(([id]) => id);
  if (!relevant.length) return null;
  const top = new Set(rankedIds.slice(0, k));
  const hits = relevant.filter((id) => top.has(id)).length;
  return hits / relevant.length;
}

export function pairwiseAccuracy(rankedIds, pairs) {
  if (!pairs.length) return null;
  const rank = new Map(rankedIds.map((id, i) => [id, i]));
  let ok = 0;
  let n = 0;
  for (const p of pairs) {
    const a = rank.get(p.preferred_job_id);
    const b = rank.get(p.other_job_id);
    if (a == null || b == null) continue;
    n += 1;
    if (a < b) ok += 1;
  }
  return n ? ok / n : null;
}

export function eligibilityViolationRate(ranked, ineligibleIds) {
  if (!ranked.length) return 0;
  const bad = ranked.filter((m) => ineligibleIds.has(m.id)).length;
  return bad / ranked.length;
}

export function duplicateRate(ranked) {
  if (!ranked.length) return 0;
  const keys = ranked.map((m) => `${(m.company || "").toLowerCase()}|${(m.title || "").toLowerCase()}`);
  const uniq = new Set(keys);
  return 1 - uniq.size / keys.length;
}

export function unsupportedClaimRate(ranked) {
  // Legacy leftover-skill gap phrasing, or contextual gaps inventing requirements without cues.
  if (!ranked.length) return 0;
  let bad = 0;
  for (const m of ranked) {
    const gaps = (m.gaps || []).join(" ").toLowerCase();
    if (/skills not mentioned in listing/.test(gaps)) bad += 1;
  }
  return bad / ranked.length;
}

export function explanationHasHireProbabilityClaim(ranked) {
  if (!ranked.length) return 0;
  let bad = 0;
  for (const m of ranked) {
    const text = m.explanation || "";
    // Disclaimers like "not a hire probability" are correct; only flag affirmative claims.
    if (/\bnot\s+(?:a\s+)?hire probability\b/i.test(text)) continue;
    if (
      /\bhire probability\b|\bprobability of being hired\b|\bchance of (?:getting|being) hired\b/i.test(
        text,
      )
    ) {
      bad += 1;
    }
  }
  return bad / ranked.length;
}

export function percentile(sortedAsc, p) {
  if (!sortedAsc.length) return null;
  const i = Math.round((p / 100) * (sortedAsc.length - 1));
  return sortedAsc[i];
}
