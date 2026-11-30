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

function jdRespCitations(positiveList) {
  return (positiveList || [])
    .filter((e) => String(e).toLowerCase().startsWith("jd_resp:"))
    .map((e) => String(e).slice("jd_resp:".length));
}

/**
 * Evaluate curated explanation checks against a match row's evidence/explanation.
 * Tight checks: jd_resp content, forbidden negatives, transferable noise.
 */
export function explanationAccuracy(matchesById, checks) {
  if (!checks?.length) return { pass: 0, total: 0, rate: null, failed: [] };
  let pass = 0;
  const failed = [];
  for (const c of checks) {
    const m = matchesById.get(c.job_id);
    if (!m) {
      if (
        c.required_positive_substrings_any?.length ||
        c.required_jd_resp_must_match_any?.length
      ) {
        failed.push({ id: c.id, reason: "job_not_in_results" });
      } else {
        pass += 1;
      }
      continue;
    }
    const positiveList = m.evidence?.positive || [];
    const positive = [...positiveList, m.explanation || ""].join("\n").toLowerCase();
    const negative = [...(m.evidence?.negative || [])].join("\n").toLowerCase();
    const transferable = [...(m.evidence?.transferable || [])].join("\n").toLowerCase();
    const jdResps = jdRespCitations(positiveList);
    let ok = true;
    let reason = "";

    for (const s of c.forbidden_positive_substrings || []) {
      if (positive.includes(String(s).toLowerCase())) {
        ok = false;
        reason = `forbidden_positive:${s}`;
        break;
      }
    }
    for (const s of c.forbidden_negative_substrings || []) {
      if (negative.includes(String(s).toLowerCase())) {
        ok = false;
        reason = `forbidden_negative:${s}`;
        break;
      }
    }
    for (const s of c.forbidden_transferable_substrings || []) {
      if (transferable.includes(String(s).toLowerCase())) {
        ok = false;
        reason = `forbidden_transferable:${s}`;
        break;
      }
    }
    for (const prefix of c.forbidden_jd_resp_prefixes || []) {
      if (jdResps.some((j) => j.toLowerCase().startsWith(String(prefix).toLowerCase()))) {
        ok = false;
        reason = `forbidden_jd_resp_prefix:${prefix}`;
        break;
      }
    }
    if (ok && c.required_positive_substrings_any?.length) {
      const hit = c.required_positive_substrings_any.some((s) =>
        positive.includes(String(s).toLowerCase()),
      );
      if (!hit) {
        ok = false;
        reason = "missing_required_positive";
      }
    }
    if (ok && c.required_jd_resp_must_match_any?.length) {
      if (!jdResps.length) {
        ok = false;
        reason = "missing_jd_resp";
      } else {
        const hit = c.required_jd_resp_must_match_any.some((needle) =>
          jdResps.some((j) => j.toLowerCase().includes(String(needle).toLowerCase())),
        );
        if (!hit) {
          ok = false;
          reason = "jd_resp_missing_required_content";
        }
      }
    }
    if (ok && c.required_negative_substrings_any?.length) {
      const hit = c.required_negative_substrings_any.some((s) =>
        negative.includes(String(s).toLowerCase()),
      );
      if (!hit) {
        ok = false;
        reason = "missing_required_negative";
      }
    }
    if (ok) pass += 1;
    else failed.push({ id: c.id, reason, job_id: c.job_id });
  }
  return { pass, total: checks.length, rate: checks.length ? pass / checks.length : null, failed };
}
