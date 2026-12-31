/**
 * Contextual / hybrid ranking (Phases 5–6) — feature-flagged via ranking_mode.
 * Default production path remains legacy matchProfile. Scores are relevance, not hire probability.
 *
 * Responsibility scores come from JD excerpt themes / extracted responsibilities
 * (required vs preferred vs mentioned), not from title-token matches labeled as responsibility.
 */
import type { ApiJob, ApiSnapshot, MatchProfileInput, MatchResult } from "./types";
import { deriveJobIntelligence, type JobIntelligence, type ResponsibilityTheme } from "./job_intelligence";
import { transferSupport } from "./capability_ontology";
import {
  canonicalSkill,
  diversifyByRoleFamily,
  hardExclusionsHit,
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

function exclusionsHit(job: ApiJob, intel: JobIntelligence, input: MatchProfileInput): boolean {
  // Same search surface as before (title/track via helper + family/themes/working_excerpt).
  // Fix: lowercase the entire haystack — previously `.toLowerCase()` bound only to the
  // second template fragment after `+`, so title/track/family kept original case.
  return hardExclusionsHit(
    job,
    input.exclusions,
    `${intel.role_family || ""} ${intel.role_subfamily || ""} ${intel.responsibility_themes.join(" ")} ${intel.working_excerpt || ""}`,
  );
}

/**
 * Career-intent themes from preferred roles, capability domains, and written direction —
 * NOT from skill tags alone (RAG/MCP skills must not make an FDE-only persona want applied_ai).
 */
function profileThemes(input: MatchProfileInput): Set<ResponsibilityTheme> {
  const out = new Set<ResponsibilityTheme>();
  for (const d of input.capability_domains || []) {
    const x = norm(d).replace(/-/g, "_");
    if (x === "applied_ai" || x === "appliedai") out.add("applied_ai");
    if (x === "data_engineering" || x === "data_engineer") out.add("data_engineering");
    if (x === "forward_deployed" || x === "fde" || x === "customer_facing") out.add("forward_deployed");
    if (x === "research_ml" || x === "machine_learning") out.add("research_ml");
    if (x === "platform") out.add("platform");
  }
  const blob = [
    input.experience_summary || "",
    input.career_direction || "",
    ...(input.responsibilities || []),
    ...(input.preferred_roles || []),
    ...((input.experience || []).flatMap((e) => [
      e.title || "",
      ...(e.responsibilities || []),
      ...(e.outcomes || []),
    ])),
    ...((input.projects || []).flatMap((p) => [p.summary || "", ...(p.outcomes || [])])),
  ]
    .join(" ")
    .toLowerCase();

  if (/\bapplied\s+ai\b|\bagentic\b|\bai\s+agents?\b|\bai\s+engineering\b/.test(blob)) out.add("applied_ai");
  if (/\bdata\s+engineer|\bdata\s+platform|\blakehouse\b/.test(blob)) out.add("data_engineering");
  if (/\bforward[\s-]?deployed|\bfde\b|customer[\s-]facing/.test(blob)) out.add("forward_deployed");
  if (/\bresearch\b|model\s+train|pytorch|tensorflow|deep\s+learning/.test(blob) && !/\bapplied\s+ai\b/.test(blob)) {
    out.add("research_ml");
  }
  for (const r of input.preferred_roles || []) {
    const t = norm(r);
    if (/applied\s+ai|ai\s+engineer/.test(t)) out.add("applied_ai");
    if (/data\s+(?:engineer|platform)/.test(t)) out.add("data_engineering");
    if (/forward/.test(t)) out.add("forward_deployed");
    if (/machine\s+learning|research/.test(t)) out.add("research_ml");
    if (/(?<!\bdata\s)platform\s+engineer|\bsre\b|\bdevops\b/.test(t)) out.add("platform");
  }
  return out;
}

/** Preferred-role families only (title intent), for FDE-only / DE-only gating. */
function preferredRoleIntent(input: MatchProfileInput): Set<ResponsibilityTheme> {
  const out = new Set<ResponsibilityTheme>();
  for (const r of input.preferred_roles || []) {
    const t = norm(r);
    if (/applied\s+ai|ai\s+engineer/.test(t)) out.add("applied_ai");
    if (/data\s+(?:engineer|platform)/.test(t)) out.add("data_engineering");
    if (/forward/.test(t)) out.add("forward_deployed");
    if (/machine\s+learning|research/.test(t)) out.add("research_ml");
  }
  for (const d of input.capability_domains || []) {
    const x = norm(d).replace(/-/g, "_");
    if (x === "applied_ai" || x === "appliedai") out.add("applied_ai");
    if (x === "data_engineering" || x === "data_engineer") out.add("data_engineering");
    if (x === "forward_deployed" || x === "fde" || x === "customer_facing") out.add("forward_deployed");
    if (x === "research_ml" || x === "machine_learning") out.add("research_ml");
  }
  return out;
}

/** True when text already ends in an ellipsis (U+2026 or ASCII "..."). */
function endsWithEllipsis(s: string): boolean {
  return /(?:\u2026|\.{3})\s*$/.test(s);
}

/**
 * Complete sentence = ends in . ! or ? with optional closing quote/paren.
 * Ellipsis endings are never complete. Display-only helper — not used in scoring.
 */
export function isCompleteJdSentence(s: string): boolean {
  const t = s.replace(/\s+/g, " ").trim();
  if (!t || endsWithEllipsis(t)) return false;
  return /[.!?]["')\]]*\s*$/.test(t);
}

function asJdRespExcerpt(body: string): string {
  const t = body.replace(/\s+/g, " ").trim();
  if (endsWithEllipsis(t)) return `jd_resp_excerpt:${t}`;
  return `jd_resp_excerpt:${t}…`;
}

/**
 * Format a JD responsibility citation for evidence.
 * Complete sentences use `jd_resp:`; hard truncations, mid-word cuts, and
 * ellipsis-truncated snippets use `jd_resp_excerpt:` (ellipsis added only when absent).
 * Display/metadata only — callers must not feed this string into scoring.
 */
export function formatJdRespCitation(cite: string, maxLen = 280): string {
  const trimmed = cite.replace(/\s+/g, " ").trim();
  if (!trimmed) return "jd_resp:";

  // Short path: still require a complete sentence — length alone is not enough.
  if (trimmed.length <= maxLen) {
    if (isCompleteJdSentence(trimmed)) return `jd_resp:${trimmed}`;
    return asJdRespExcerpt(trimmed);
  }

  // Over budget: keep leading complete sentence(s) that fit.
  const sentences = trimmed.match(/[^.!?]+[.!?]+(?:["')\]]+)?|[^.!?]+$/g) || [trimmed];
  let acc = "";
  for (const raw of sentences) {
    const s = raw.trim();
    if (!s) continue;
    const next = acc ? `${acc} ${s}` : s;
    if (next.length <= maxLen) acc = next;
    else break;
  }
  if (acc.length >= 28 && isCompleteJdSentence(acc)) {
    return `jd_resp:${acc}`;
  }
  if (acc.length >= 28) {
    return asJdRespExcerpt(acc);
  }
  const cut = trimmed.slice(0, maxLen);
  const at = cut.lastIndexOf(" ");
  const excerpt = (at > 40 ? cut.slice(0, at) : cut).trim();
  return asJdRespExcerpt(excerpt);
}

function isPeopleManagerTitle(title: string): boolean {
  const t = norm(title);
  if (/\b(?:engineering\s+manager|engineering\s+director|director of engineering|head of engineering|vp engineering|vice president)\b/.test(t)) {
    return true;
  }
  if (/\b(?:manager|director|head of|vp\b|vice president)\b/.test(t) && /\b(?:ai|ml|data|platform|software|engineering)\b/.test(t)) {
    // "Engineering Manager, AI Engineering" / "Manager, Data Platform"
    if (/\bproduct manager\b|\bprogram manager\b|\btechnical program\b|\bproject manager\b/.test(t)) return false;
    return /\bmanager\b|\bdirector\b|\bhead of\b|\bvp\b/.test(t);
  }
  return false;
}

function profileWantsPeopleManager(input: MatchProfileInput): boolean {
  return (input.preferred_roles || []).some((r) =>
    /\b(?:manager|director|head of|vp\b|vice president)\b/i.test(r),
  );
}

function snippetOverlap(input: MatchProfileInput, intel: JobIntelligence): number {
  const needles = [
    ...(input.responsibilities || []),
    input.experience_summary || "",
    ...((input.experience || []).flatMap((e) => e.responsibilities || [])),
  ]
    .map(norm)
    .filter((s) => s.length >= 4);
  if (!needles.length || !intel.responsibilities.length) return 0;
  const hay = intel.responsibilities.join(" ").toLowerCase();
  let hits = 0;
  for (const n of needles) {
    const tokens = n.split(/\s+/).filter((t) => t.length > 3).slice(0, 6);
    if (!tokens.length) continue;
    if (tokens.filter((t) => hay.includes(t)).length >= Math.min(2, tokens.length)) hits += 1;
  }
  return Math.min(1, hits / Math.max(1, Math.min(3, needles.length)));
}

/**
 * Responsibility alignment from JD themes + extracted responsibilities.
 * Title-family affinity is a small secondary signal only — never labeled as responsibility=1.0 alone.
 */
function responsibilityAlignment(
  input: MatchProfileInput,
  job: ApiJob,
  intel: JobIntelligence,
): { score: number; evidence: string[]; unknown: boolean; title_affinity: number } {
  const evidence: string[] = [];
  const want = profileThemes(input);
  const have = new Set(intel.responsibility_themes);
  const roles = (input.preferred_roles || []).map(norm);

  let bestFamily = 0;
  for (const r of roles) bestFamily = Math.max(bestFamily, roleFamilyScore(job.title, r));

  let score = 0.35;
  const unknown = intel.responsibilities.length === 0 && !(intel.working_excerpt || job.description_excerpt || "");

  const roleIntent = preferredRoleIntent(input);
  const fdeOnly =
    roleIntent.has("forward_deployed") &&
    !roleIntent.has("applied_ai") &&
    !roleIntent.has("data_engineering");

  // Theme intersection (primary).
  const overlap = [...want].filter((t) => have.has(t));
  if (overlap.length) {
    // FDE-only: applied_ai overlap must not dominate actual FDE responsibilities.
    const scoredOverlap = fdeOnly ? overlap.filter((t) => t !== "applied_ai" || have.has("forward_deployed")) : overlap;
    if (scoredOverlap.length) {
      score += Math.min(0.45, 0.22 * scoredOverlap.length);
      for (const t of scoredOverlap.slice(0, 3)) evidence.push(`theme:${t}`);
    }
  } else if (want.size && intel.theme_evidence.length === 0 && !intel.working_excerpt) {
    evidence.push("themes_unknown");
  }

  // Applied AI must be JD-evidenced — never inferred from generic "engineering".
  // Missing an *extra* preferred family is not a negative when the persona also wants DE.
  if (want.has("applied_ai") && !fdeOnly) {
    if (have.has("applied_ai")) {
      score = Math.min(1, score + 0.25);
      if (!evidence.includes("theme:applied_ai")) evidence.push("applied_ai_orientation");
    } else if (have.has("research_ml") && !have.has("forward_deployed")) {
      // Classical model-training ML without FDE/applied cues.
      score = Math.max(0.12, score - 0.28);
      evidence.push("research_ml_mismatch");
    } else if (have.has("research_ml") && have.has("forward_deployed")) {
      // Partner/research hybrid FDE: mild caution only.
      score = Math.max(0.3, score - 0.05);
      evidence.push("research_adjacent_fde");
    }
    // Intentionally no de_without_applied_ai_jd penalty: a mixed DE+Applied-AI persona
    // should keep strong DEs high; applied-AI-only personas simply won't boost DEs.
  }

  if (want.has("forward_deployed")) {
    if (have.has("forward_deployed") || intel.role_family === "forward_deployed") {
      score = Math.min(1, score + (fdeOnly ? 0.28 : 0.18));
      evidence.push("customer_facing_alignment");
    } else if (intel.customer_facing === true) {
      score = Math.min(1, score + 0.08);
      evidence.push("customer_facing_alignment");
    } else if (fdeOnly && have.has("applied_ai") && !have.has("forward_deployed")) {
      // Applied-AI title without FDE responsibilities: keep below real FDEs.
      score = Math.min(score, 0.52);
      evidence.push("applied_ai_without_fde");
    }
  }

  if (want.has("data_engineering") && have.has("data_engineering")) {
    score = Math.min(1, score + 0.08);
    if (!evidence.some((e) => e.includes("data_engineering"))) evidence.push("theme:data_engineering");
  }

  // Snippet / summary overlap with extracted responsibilities.
  const snip = snippetOverlap(input, intel);
  if (snip > 0) {
    score = Math.min(1, score + 0.12 * snip);
    evidence.push("responsibility_snippet_overlap");
  }

  // Cite a real responsibility sentence only — never title headers, culture, or hiring pitch.
  // Prefer concrete work sentences (already sorted by intelligence layer).
  // Prefer complete sentences; mark truncations as jd_resp_excerpt (display-only — no score impact).
  const cite =
    intel.responsibilities.find((r) => {
      if (!r || r.length < 28) return false;
      const flat = r.replace(/[\u2018\u2019\u2032]/g, "'");
      return !/\bis on the hunt for\b/i.test(flat) && !/\byou(?:'ll| will) join a team of\b/i.test(flat);
    }) || intel.responsibilities.find((r) => r && r.length >= 28);
  if (cite && (have.has("applied_ai") || have.has("forward_deployed") || have.has("data_engineering"))) {
    evidence.push(formatJdRespCitation(cite));
  } else if (!intel.responsibilities.length) {
    evidence.push("responsibilities_unverified");
  }

  // Hard negative: generic platform vs data-platform intent (Slice 1 discriminator).
  if (
    roles.some((r) => /data\s+platform|data\s+engineer/.test(r)) &&
    (have.has("platform") || intel.role_family === "platform_engineering") &&
    !have.has("data_engineering")
  ) {
    score = Math.min(score, 0.22);
    evidence.push("generic_platform_vs_data");
  }

  // Small title affinity only (≤0.12). Never emit title_match as responsibility evidence.
  // FDE-only gets a slightly stronger title pull toward actual FDE titles.
  const titleBoost = (fdeOnly ? 0.18 : 0.12) * bestFamily;
  score = Math.min(1, score + titleBoost);

  // Cap when themes/responsibilities are thin.
  if (!intel.theme_evidence.length && !intel.responsibilities.length) {
    score = Math.min(score, 0.55);
  }
  // Unverified DE theme on non-DE titles should not beat actual DEs.
  if (
    evidence.includes("theme:data_engineering") &&
    intel.theme_evidence.includes("jd_data_engineering_cues") === false &&
    intel.role_family !== "data_engineering" &&
    !intel.responsibilities.length
  ) {
    score = Math.min(score, 0.5);
  }

  return {
    score: Math.max(0, Math.min(1, score)),
    evidence,
    unknown,
    title_affinity: bestFamily,
  };
}

function demonstratedExperience(input: MatchProfileInput, intel: JobIntelligence): {
  score: number;
  evidence: string[];
  unknown: boolean;
} {
  const years = input.years_experience;
  const required = intel.experience_years_min;
  const evidence: string[] = [];

  // years_by_domain can refine when present (omitted = unknown, not a lack).
  const domainYears = input.years_by_domain || {};
  const domainVals = Object.values(domainYears).filter((n) => typeof n === "number" && Number.isFinite(n));
  const effectiveYears =
    years != null && Number.isFinite(years)
      ? years
      : domainVals.length
        ? Math.max(...domainVals)
        : null;

  if (effectiveYears == null) {
    return { score: 0.55, evidence: ["years_unknown"], unknown: true };
  }
  if (required == null) {
    const sen = (input.seniority || "").toLowerCase();
    if (sen === "senior" || effectiveYears >= 5) return { score: 0.72, evidence: ["seniority_soft"], unknown: true };
    return { score: 0.6, evidence: ["years_no_jd_requirement"], unknown: true };
  }
  const gap = required - effectiveYears;
  if (gap <= 0) {
    evidence.push("years_meet_requirement");
    return { score: 1, evidence, unknown: false };
  }
  if (gap <= 2) return { score: 0.7, evidence: ["years_near"], unknown: false };
  if (gap <= 4) return { score: 0.4, evidence: ["years_gap"], unknown: false };
  return { score: 0.2, evidence: ["years_large_gap"], unknown: false };
}

function careerDirectionScore(input: MatchProfileInput, intel: JobIntelligence): number {
  const summary = norm(input.experience_summary || input.career_direction || "");
  if (!summary) return 0.55; // omitted = unknown midpoint
  let s = 0.5;
  const have = new Set(intel.responsibility_themes);
  if (/applied ai|rag|mcp|agent/.test(summary) && have.has("applied_ai")) s += 0.3;
  if (/applied ai|rag|mcp|agent/.test(summary) && have.has("forward_deployed")) s += 0.15;
  if (/data engineer|lakehouse|databricks/.test(summary) && have.has("data_engineering")) s += 0.25;
  if (/machine learning|model training|research/.test(summary) && have.has("research_ml")) s += 0.25;
  if (/applied ai|rag|fde|forward deployed/.test(summary) && have.has("research_ml") && !have.has("applied_ai")) s -= 0.25;
  // Structured experience titles / outcomes nudge career fit when provided.
  const expBlob = (input.experience || [])
    .map((e) => `${e.title || ""} ${(e.outcomes || []).join(" ")}`)
    .join(" ")
    .toLowerCase();
  if (expBlob) {
    if (/applied ai|rag|agent/.test(expBlob) && have.has("applied_ai")) s += 0.1;
    if (/data engineer|etl|pipeline/.test(expBlob) && have.has("data_engineering")) s += 0.08;
  }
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
  const skills = [...new Set((input.skills || []).map(canonicalSkill).filter(Boolean))];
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

    let bestRole = 0;
    for (const r of roles) bestRole = Math.max(bestRole, roleFamilyScore(job.title, r));
    const roleIntent = preferredRoleIntent(input);
    // Domain rescue only for themes the persona actually intends (roles/domains),
    // never from skill-tag leakage — and never to reopen Slice-1 platform false opens.
    const domainRescue =
      [...roleIntent].some((t) => intel.responsibility_themes.includes(t)) ||
      (roleIntent.has("applied_ai") && intel.role_subfamily === "applied_ai") ||
      (roleIntent.has("forward_deployed") && intel.role_family === "forward_deployed");
    if (roles.length && bestRole < 0.55 && !domainRescue) continue;

    // Slice 1 discriminator: Data Platform / DE preferred roles must not open
    // generic Platform Engineer (even if ABOUT copy mentions AI agents).
    const wantsDataPlatform = roles.some((r) => /data\s+platform|data\s+engineer/.test(r));
    const genericPlatformTitle =
      /(?<!\bdata\s)\bplatform\s+engineer\b/i.test(job.title || "") &&
      !/\bdata\s+(?:platform|engineer)\b/i.test(job.title || "");
    if (
      wantsDataPlatform &&
      (genericPlatformTitle ||
        intel.role_family === "platform_engineering" ||
        intel.responsibility_themes.includes("platform")) &&
      !intel.responsibility_themes.includes("data_engineering") &&
      bestRole < 0.75
    ) {
      continue;
    }

    const resp = responsibilityAlignment(input, job, intel);
    const demo = demonstratedExperience(input, intel);
    const tech = transferSupport(skills, intel.scored_technologies, intel.mentioned_technologies);
    let sen = seniorityScore(input, job);
    const career = careerDirectionScore(input, intel);
    const peopleMgrVsIc =
      isPeopleManagerTitle(job.title || "") &&
      !profileWantsPeopleManager(input) &&
      ["senior", "staff", "principal", "mid"].includes(norm(input.seniority || ""));
    if (peopleMgrVsIc) {
      sen = Math.min(sen, 0.12);
    }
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

    if (mode === "deep") {
      raw = raw * 0.85 + 0.15 * resp.score;
    }
    // People-manager titles must not outrank senior IC DEs/FDEs for an IC profile.
    if (peopleMgrVsIc) {
      raw = Math.min(raw * 0.55, 0.58);
    }

    const positive = [
      ...resp.evidence.filter(
        (e) =>
          !/mismatch|gap|generic|without_applied|without_fde|unverified|unknown|themes_unknown/.test(e),
      ),
      ...tech.direct_hits.map((s) => `direct_skill:${s}`),
    ];
    const negative = [
      ...resp.evidence.filter((e) => /mismatch|gap|generic|without_applied|without_fde/.test(e)),
      ...demo.evidence.filter((e) => /gap/.test(e)),
      ...(peopleMgrVsIc ? ["people_manager_vs_ic"] : []),
    ];
    const unknown: string[] = [];
    if (
      resp.unknown ||
      resp.evidence.includes("responsibilities_unverified") ||
      resp.evidence.includes("responsibility_unverified")
    ) {
      unknown.push("responsibilities_unverified");
    }
    if (demo.unknown) unknown.push("experience_requirement_unknown");
    // Listing often doesn't distinguish required vs mentioned — that is unknown, not a miss.
    if (!intel.required_technologies.length && intel.mentioned_technologies.length) {
      unknown.push("required_tech_unspecified");
    }

    // Exact canonical skill overlap only — no substring ("go" in "golang" is OK via
    // alias; "r" in "spark" / "java" in "javascript" must not count).
    const matchingSkills = skills.filter((s) =>
      intel.mentioned_technologies.some((t) => canonicalSkill(t) === s),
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
      resp.evidence[0] ? `Responsibility: ${resp.evidence.slice(0, 2).join(", ")}` : null,
      matchingSkills.length ? `Technical overlap: ${matchingSkills.slice(0, 5).join(", ")}` : "Limited direct technical overlap",
      tech.evidence.length ? `Transferable (required/preferred): ${tech.evidence.slice(0, 2).join(", ")}` : null,
      `Confidence ${confidence.toFixed(2)} (evidence-limited)`,
      job.remote_scope === "global"
        ? `Worldwide-remote (${job.work_arrangement})`
        : `Canada-eligible (${job.work_arrangement}, scope=${job.remote_scope})`,
      job.salary_available
        ? `Advertised pay up to ${job.salary_currency} ${Math.round(job.salary_max || 0).toLocaleString()}`
        : "No advertised annual salary",
    ].filter(Boolean);

    let family: string | null = intel.role_family;
    if (intel.responsibility_themes.includes("applied_ai")) family = "ai";
    else if (intel.responsibility_themes.includes("forward_deployed")) family = "forward_deployed";
    else if (intel.responsibility_themes.includes("data_engineering")) family = "data";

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

  const byRelevance = (a: Scored, b: Scored) => {
    const aGlobal = (a.remote_scope || "").toLowerCase() === "global" ? 1 : 0;
    const bGlobal = (b.remote_scope || "").toLowerCase() === "global" ? 1 : 0;
    if (aGlobal !== bGlobal) return aGlobal - bGlobal;
    if (b.match_score !== a.match_score) return b.match_score - a.match_score;
    // Tie-break: stronger JD responsibility, then technical overlap.
    const ar = a.score_breakdown?.responsibility ?? 0;
    const br = b.score_breakdown?.responsibility ?? 0;
    if (br !== ar) return br - ar;
    const at = a.score_breakdown?.technical ?? 0;
    const bt = b.score_breakdown?.technical ?? 0;
    if (bt !== at) return bt - at;
    return a.title.localeCompare(b.title);
  };
  scored.sort(byRelevance);

  // Diversity chooses who enters the shortlist; final order stays by relevance.
  const diversified = diversifyByRoleFamily(scored, { limit, scoreSlack: 5 });
  diversified.sort(byRelevance);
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
      role_matching: "contextual_jd_themes_plus_capabilities",
    },
  };
}

/**
 * Stable algorithm identifiers for consuming agents — not git SHAs.
 * Bump the version segment only when that path's scoring semantics change.
 */
export const RANKER_VERSIONS = {
  legacy: "githired.match.legacy.v1",
  contextual: "githired.match.contextual.v1",
  fast: "githired.match.contextual.fast.v1",
  deep: "githired.match.contextual.deep.v1",
} as const;

export type RankerMode = keyof typeof RANKER_VERSIONS;

export function rankerVersionFor(mode: string): string {
  const m = (mode || "legacy").toLowerCase();
  if (m === "contextual") return RANKER_VERSIONS.contextual;
  if (m === "fast") return RANKER_VERSIONS.fast;
  if (m === "deep") return RANKER_VERSIONS.deep;
  return RANKER_VERSIONS.legacy;
}

/** Dispatch helper used by MCP/REST. Adds ranking_mode + ranker_version metadata. */
export function matchProfileWithMode(snapshot: ApiSnapshot, input: MatchProfileInput) {
  const mode = (input.ranking_mode || "legacy").toLowerCase();
  if (mode === "contextual" || mode === "deep" || mode === "fast") {
    if (mode === "fast") {
      // Intentional alias: fast uses the same scoring path as contextual.
      // Only top-level and per-match ranking_mode metadata differ (ranker_version=fast).
      const result = matchProfileContextual(snapshot, { ...input, ranking_mode: "contextual" });
      return {
        ...result,
        ranking_mode: "fast" as const,
        ranker_version: RANKER_VERSIONS.fast,
        matches: result.matches.map((m) => ({ ...m, ranking_mode: "fast" })),
      };
    }
    const resolved = mode === "deep" ? "deep" : "contextual";
    const result = matchProfileContextual(snapshot, {
      ...input,
      ranking_mode: resolved,
    });
    return {
      ...result,
      ranking_mode: resolved,
      ranker_version: rankerVersionFor(resolved),
    };
  }
  const legacy = matchProfile(snapshot, input);
  return {
    ...legacy,
    ranking_mode: "legacy" as const,
    ranker_version: RANKER_VERSIONS.legacy,
  };
}
