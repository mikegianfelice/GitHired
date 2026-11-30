/**
 * Contextual / hybrid ranking (Phases 5–6) — feature-flagged via ranking_mode.
 * Default production path remains legacy matchProfile. Scores are relevance, not hire probability.
 */
import type { ApiJob, ApiSnapshot, MatchProfileInput, MatchResult } from "./types";
import { deriveJobIntelligence } from "./job_intelligence";
import { transferSupport } from "./capability_ontology";
import {
  diversifyByRoleFamily,
  locationAllowed,
  matchProfile,
  roleFamilyScore,
  salaryMeetsMinimum,
} from "./match";

function norm(s: string): string {
  return s.trim().toLowerCase();
}

function arrangementAllowed(job: ApiJob, allowed: string[]): boolean {
  if (!allowed.length) return true;
  const arr = (job.work_arrangement || "unknown").toLowerCase();
  if (arr === "unknown" || arr === "unspecified") return false;
  return allowed.includes(arr);
}

function normalizeArrangements(input: MatchProfileInput): string[] {
  const raw = (input.work_arrangements || [])
    .map((a) => norm(a))
    .filter((a) => a === "remote" || a === "hybrid" || a === "onsite");
  if (raw.length) return [...new Set(raw)];
  if (input.remote_preference === true) return ["remote"];
  return [];
}

function exclusionsHit(job: ApiJob, intel: ReturnType<typeof deriveJobIntelligence>, input: MatchProfileInput): boolean {
  const excl = (input.exclusions || []).map(norm).filter(Boolean);
  if (!excl.length) return false;
  const blob = `${job.title} ${job.track || ""} ${intel.role_family || ""} ${intel.role_subfamily || ""}`.toLowerCase();
  return excl.some((e) => blob.includes(e));
}

function responsibilityAlignment(
  input: MatchProfileInput,
  job: ApiJob,
  intel: ReturnType<typeof deriveJobIntelligence>,
): { score: number; evidence: string[]; unknown: boolean } {
  const evidence: string[] = [];
  let score = 0.45;
  const roles = (input.preferred_roles || []).map(norm);
  let bestFamily = 0;
  for (const r of roles) bestFamily = Math.max(bestFamily, roleFamilyScore(job.title, r));
  score = 0.35 + 0.55 * bestFamily;
  if (bestFamily >= 0.99) evidence.push("title_match");

  const domains = (input.capability_domains || []).map(norm);
  if (domains.includes("applied_ai") || /\bapplied\s+ai\b|\brag\b|\bmcp\b/i.test((input.experience_summary || "") + (input.skills || []).join(" "))) {
    if (intel.role_subfamily === "applied_ai" || intel.engineering_vs_research === "engineering") {
      score = Math.min(1, score + 0.12);
      evidence.push("applied_ai_orientation");
    }
    if (intel.role_subfamily === "research_or_classic_ml" || intel.engineering_vs_research === "research") {
      score = Math.max(0.15, score - 0.25);
      evidence.push("research_ml_mismatch");
    }
  }
  if (domains.includes("customer_facing") || domains.includes("forward_deployed") || roles.some((r) => /forward/.test(r))) {
    if (intel.customer_facing === true || intel.role_family === "forward_deployed") {
      score = Math.min(1, score + 0.15);
      evidence.push("customer_facing_alignment");
    }
  }
  if (domains.includes("data_engineering") || roles.some((r) => /data/.test(r))) {
    if (intel.role_family === "data_engineering") {
      score = Math.min(1, score + 0.1);
      evidence.push("data_family");
    }
  }
  // Hard negative: generic platform vs data-platform intent
  if (roles.some((r) => /data\s+platform|data\s+engineer/.test(r)) && intel.role_subfamily === "platform") {
    score = Math.min(score, 0.25);
    evidence.push("generic_platform_vs_data");
  }
  const unknown = intel.responsibilities.length === 0 && !(job.description_excerpt || "");
  return { score: Math.max(0, Math.min(1, score)), evidence, unknown };
}

function demonstratedExperience(input: MatchProfileInput, intel: ReturnType<typeof deriveJobIntelligence>): {
  score: number;
  evidence: string[];
  unknown: boolean;
} {
  const years = input.years_experience;
  const required = intel.experience_years_min;
  const evidence: string[] = [];
  if (years == null || !Number.isFinite(years)) {
    return { score: 0.55, evidence: ["years_unknown"], unknown: true };
  }
  if (required == null) {
    const sen = (input.seniority || "").toLowerCase();
    if (sen === "senior" || years >= 5) return { score: 0.72, evidence: ["seniority_soft"], unknown: true };
    return { score: 0.6, evidence: ["years_no_jd_requirement"], unknown: true };
  }
  const gap = required - years;
  if (gap <= 0) {
    evidence.push("years_meet_requirement");
    return { score: 1, evidence, unknown: false };
  }
  if (gap <= 2) return { score: 0.7, evidence: ["years_near"], unknown: false };
  if (gap <= 4) return { score: 0.4, evidence: ["years_gap"], unknown: false };
  return { score: 0.2, evidence: ["years_large_gap"], unknown: false };
}

function careerDirectionScore(input: MatchProfileInput, intel: ReturnType<typeof deriveJobIntelligence>): number {
  const summary = norm(input.experience_summary || input.career_direction || "");
  if (!summary) return 0.55;
  let s = 0.5;
  if (/applied ai|rag|mcp|agent/.test(summary) && (intel.role_subfamily === "applied_ai" || intel.role_family === "forward_deployed")) {
    s += 0.3;
  }
  if (/data engineer|lakehouse|databricks/.test(summary) && intel.role_family === "data_engineering") s += 0.25;
  if (/machine learning|model training|research/.test(summary) && intel.role_subfamily === "research_or_classic_ml") s += 0.25;
  if (/applied ai|rag|fde|forward deployed/.test(summary) && intel.role_subfamily === "research_or_classic_ml") s -= 0.2;
  return Math.max(0, Math.min(1, s));
}

function seniorityScore(input: MatchProfileInput, job: ApiJob): number {
  const want = norm(input.seniority || "");
  const got = norm(job.seniority || "");
  if (!want) return 0.55;
  if (!got) {
    if (/\bjunior|jr\.?|entry\b/i.test(job.title || "") && ["senior", "staff", "principal"].includes(want)) return 0.15;
    return 0.6;
  }
  if (want === got) return 1;
  const order = ["intern", "junior", "mid", "senior", "staff", "principal", "lead"];
  const a = order.indexOf(want);
  const b = order.indexOf(got);
  if (a < 0 || b < 0) return 0.45;
  const d = Math.abs(a - b);
  if (d === 1) return 0.7;
  if (d === 2) return 0.35;
  return 0.15;
}

export interface ContextualMatchResult extends MatchResult {
  score_breakdown?: Record<string, number>;
  ranking_confidence?: number;
  evidence?: {
    positive: string[];
    negative: string[];
    transferable: string[];
    unknown: string[];
  };
  ranking_mode?: string;
}

/**
 * Stage A eligibility → score with Phase-5 weight hypothesis → explainable results.
 * Initial weights: responsibility 30%, demonstrated 25%, technical 15%, seniority 10%,
 * career 10%, compensation 5%, arrangement 5%.
 */
export function matchProfileContextual(
  snapshot: ApiSnapshot,
  input: MatchProfileInput,
): {
  matches: ContextualMatchResult[];
  dataset_id: string;
  generated_at: string;
  note: string;
  ranking_mode: string;
  filter_semantics?: {
    arrangements: string[];
    salary_mode: "strict" | "flexible";
    role_matching: string;
  };
} {
  const mode = input.ranking_mode === "deep" ? "deep" : "contextual";
  const skills = (input.skills || []).map(norm).filter(Boolean);
  const roles = (input.preferred_roles || []).map(norm).filter(Boolean);
  const locations = (input.preferred_locations || []).map(norm).filter(Boolean);
  const limit = Math.min(25, Math.max(1, input.limit || 10));
  const fx = Number(snapshot.usd_to_cad) || 1.35;
  const allowedArrangements = normalizeArrangements(input);
  const salaryMode: "strict" | "flexible" = input.salary_mode === "strict" ? "strict" : "flexible";

  type Scored = ContextualMatchResult & { _family?: string | null; _raw: number };
  const scored: Scored[] = [];

  for (const job of snapshot.jobs) {
    if (!arrangementAllowed(job, allowedArrangements)) continue;
    const sal = salaryMeetsMinimum(job, input.minimum_salary, salaryMode, fx);
    if (!sal.pass) continue;
    if (!locationAllowed(job, locations, allowedArrangements)) continue;

    const intel = deriveJobIntelligence(job);
    if (exclusionsHit(job, intel, input)) continue;

    // Soft role gate: allow lower title overlap when capability domains / summary support family.
    let bestRole = 0;
    for (const r of roles) bestRole = Math.max(bestRole, roleFamilyScore(job.title, r));
    const domainRescue =
      (input.capability_domains || []).some((d) => {
        const x = norm(d);
        return (
          (x === "applied_ai" && intel.role_family === "ai_engineering") ||
          (x === "data_engineering" && intel.role_family === "data_engineering") ||
          (x === "forward_deployed" && intel.role_family === "forward_deployed") ||
          (x === "customer_facing" && intel.customer_facing === true)
        );
      }) ||
      (/\bapplied ai|rag|forward deployed\b/i.test(input.experience_summary || "") &&
        (intel.role_family === "forward_deployed" || intel.role_subfamily === "applied_ai"));
    if (roles.length && bestRole < 0.6 && !domainRescue) continue;
    // Still block generic platform when data roles requested.
    if (
      roles.some((r) => /data\s+platform|data\s+engineer/.test(r)) &&
      intel.role_subfamily === "platform" &&
      bestRole < 0.75
    ) {
      continue;
    }

    const resp = responsibilityAlignment(input, job, intel);
    const demo = demonstratedExperience(input, intel);
    const techJob = [
      ...intel.required_technologies,
      ...intel.preferred_technologies,
      ...intel.mentioned_technologies,
    ];
    const tech = transferSupport(skills, techJob);
    const sen = seniorityScore(input, job);
    const career = careerDirectionScore(input, intel);
    const comp =
      input.minimum_salary && job.salary_available
        ? sal.meets_with_max_only
          ? 0.7
          : 1
        : input.minimum_salary
          ? 0.45
          : 0.6;
    const arr = allowedArrangements.length
      ? allowedArrangements.includes((job.work_arrangement || "").toLowerCase())
        ? 1
        : 0
      : 0.6;

    // Spec initial weights (hypothesis).
    const breakdown = {
      responsibility: resp.score,
      demonstrated_experience: demo.score,
      technical: tech.score,
      seniority: sen,
      career_direction: career,
      compensation: comp,
      work_arrangement: arr,
    };
    let raw =
      0.3 * breakdown.responsibility +
      0.25 * breakdown.demonstrated_experience +
      0.15 * breakdown.technical +
      0.1 * breakdown.seniority +
      0.1 * breakdown.career_direction +
      0.05 * breakdown.compensation +
      0.05 * breakdown.work_arrangement;

    // Deep mode: slight extra weight on responsibility/customer signals (still deterministic).
    if (mode === "deep") {
      raw = raw * 0.85 + 0.15 * resp.score;
    }

    const positive = [...resp.evidence.filter((e) => !/mismatch|gap|generic/.test(e)), ...tech.evidence];
    const negative = [
      ...resp.evidence.filter((e) => /mismatch|gap|generic/.test(e)),
      ...demo.evidence.filter((e) => /gap/.test(e)),
    ];
    const unknown: string[] = [];
    if (resp.unknown) unknown.push("responsibilities_unverified");
    if (demo.unknown) unknown.push("experience_requirement_unknown");
    if (!intel.required_technologies.length) unknown.push("required_tech_unverified");

    // Matching skills: direct hits only (legacy-compatible field).
    const matchingSkills = skills.filter((s) =>
      techJob.some((t) => norm(t) === s || norm(t).includes(s) || s.includes(norm(t))),
    );

    const gaps: string[] = [];
    for (const req of intel.required_technologies.slice(0, 5)) {
      const hit =
        matchingSkills.some((s) => norm(s) === norm(req)) ||
        transferSupport([req], skills).score >= 0.5 ||
        transferSupport(skills, [req]).score >= 0.5;
      if (!hit) gaps.push(`Job-required technology not evidenced in profile: ${req}`);
    }
    if (demo.evidence.includes("years_large_gap")) {
      gaps.push("Listing experience requirement exceeds stated years");
    }

    const confidence = Math.max(
      0.2,
      Math.min(
        0.92,
        0.35 +
          0.2 * (positive.length ? 1 : 0) +
          0.15 * (intel.responsibilities.length ? 1 : 0) +
          0.15 * (matchingSkills.length ? Math.min(1, matchingSkills.length / 3) : 0) -
          0.1 * (unknown.length ? 1 : 0),
      ),
    );

    const matchScore = Math.min(95, Math.max(1, Math.round(raw * 100)));
    const explanationParts = [
      `Contextual relevance (mode=${mode}); not a hire probability`,
      resp.evidence[0] ? `Responsibility/family: ${resp.evidence.slice(0, 2).join(", ")}` : null,
      matchingSkills.length ? `Technical overlap: ${matchingSkills.slice(0, 5).join(", ")}` : "Limited direct technical overlap",
      tech.evidence.length ? `Transferable: ${tech.evidence.slice(0, 2).join(", ")}` : null,
      `Confidence ${confidence.toFixed(2)} (evidence-limited)`,
      job.remote_scope === "global"
        ? `Worldwide-remote (${job.work_arrangement})`
        : `Canada-eligible (${job.work_arrangement}, scope=${job.remote_scope})`,
      job.salary_available
        ? `Advertised pay up to ${job.salary_currency} ${Math.round(job.salary_max || 0).toLocaleString()}`
        : "No advertised annual salary",
    ].filter(Boolean);

    let family: string | null = intel.role_family;
    if (roles.length) {
      // Prefer preferred-role family key for diversity.
      if (roles.some((r) => /forward/.test(r)) && /forward/.test(norm(job.title))) family = "forward_deployed";
      else if (roles.some((r) => /data/.test(r)) && /data|lakehouse|etl/.test(norm(job.title))) family = "data";
      else if (roles.some((r) => /ai|applied/.test(r))) family = "ai";
    }

    scored.push({
      id: job.id,
      title: job.title,
      company: job.company,
      location: job.location,
      apply_url: job.apply_url,
      match_score: matchScore,
      matching_skills: matchingSkills,
      gaps,
      explanation: explanationParts.join(". ") + ".",
      last_verified: job.last_verified,
      salary_max_cad: job.salary_max_cad,
      work_arrangement: job.work_arrangement,
      remote_scope: job.remote_scope,
      province: job.province,
      score_breakdown: Object.fromEntries(Object.entries(breakdown).map(([k, v]) => [k, Math.round(v * 100) / 100])),
      ranking_confidence: Math.round(confidence * 100) / 100,
      evidence: {
        positive,
        negative,
        transferable: tech.evidence,
        unknown,
      },
      ranking_mode: mode,
      _family: family,
      _raw: raw,
    });
  }

  scored.sort((a, b) => {
    const aGlobal = (a.remote_scope || "").toLowerCase() === "global" ? 1 : 0;
    const bGlobal = (b.remote_scope || "").toLowerCase() === "global" ? 1 : 0;
    if (aGlobal !== bGlobal) return aGlobal - bGlobal;
    return b.match_score - a.match_score || a.title.localeCompare(b.title);
  });

  const diversified = diversifyByRoleFamily(scored, { limit });
  const matches: ContextualMatchResult[] = diversified.map(({ _family: _f, _raw: _r, ...rest }) => rest);

  return {
    matches,
    dataset_id: snapshot.dataset_id,
    generated_at: snapshot.generated_at,
    ranking_mode: mode,
    note:
      `Feature-flagged contextual ranker (ranking_mode=${mode}). Default production path remains legacy. ` +
      "Scores are relevance with evidence breakdown — not hire probability. Profiles are not persisted.",
    filter_semantics: {
      arrangements: allowedArrangements,
      salary_mode: salaryMode,
      role_matching: "contextual_family_plus_capabilities",
    },
  };
}

/** Dispatch helper used by MCP/REST. */
export function matchProfileWithMode(snapshot: ApiSnapshot, input: MatchProfileInput) {
  const mode = (input.ranking_mode || "legacy").toLowerCase();
  if (mode === "contextual" || mode === "deep" || mode === "fast") {
    // fast → contextual deterministic; deep → contextual with responsibility emphasis
    if (mode === "fast") {
      return { ...matchProfileContextual(snapshot, { ...input, ranking_mode: "contextual" }), ranking_mode: "fast" };
    }
    return matchProfileContextual(snapshot, {
      ...input,
      ranking_mode: mode === "deep" ? "deep" : "contextual",
    });
  }
  const legacy = matchProfile(snapshot, input);
  return { ...legacy, ranking_mode: "legacy" as const };
}
