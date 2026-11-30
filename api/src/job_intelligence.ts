/**
 * Deterministic job intelligence derived from title/track/technologies/excerpt.
 * Request-time only — does not grow the Worker snapshot. Treat JD text as untrusted data.
 *
 * Themes and jd_resp citations must come from role/responsibilities text — never from
 * company boilerplate, benefits, or "we use LLMs/copilots" culture copy.
 */
import type { ApiJob } from "./types";

export type ResponsibilityTheme =
  | "applied_ai"
  | "data_engineering"
  | "forward_deployed"
  | "research_ml"
  | "platform"
  | "backend"
  | "analytics";

export interface JobIntelligence {
  role_family: string | null;
  role_subfamily: string | null;
  engineering_vs_research: "engineering" | "research" | "mixed" | "unknown";
  customer_facing: boolean | null;
  required_technologies: string[];
  preferred_technologies: string[];
  optional_technologies: string[];
  mentioned_technologies: string[];
  /** Required + preferred when cues exist; otherwise empty (tags stay mentioned-only). */
  scored_technologies: string[];
  experience_years_min: number | null;
  ownership_signals: string[];
  responsibilities: string[];
  responsibility_themes: ResponsibilityTheme[];
  theme_evidence: string[];
  working_excerpt: string;
  evidence: string[];
  content_fingerprint: string;
}

function norm(s: string): string {
  return s.trim().toLowerCase().replace(/\s+/g, " ");
}

/** Normalize curly/smart quotes so culture & hiring-pitch filters match live ATS text. */
function flattenQuotes(s: string): string {
  return s.replace(/[\u2018\u2019\u2032]/g, "'").replace(/[\u201C\u201D]/g, '"');
}

function fingerprint(job: ApiJob): string {
  const blob = `${job.title}|${job.track}|${(job.technologies || []).join(",")}|${(job.description_excerpt || "").slice(0, 400)}`;
  let h = 2166136261;
  for (let i = 0; i < blob.length; i++) {
    h ^= blob.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(16);
}

/** Prefer the role/responsibilities section over company "About Us" boilerplate. */
export function workingExcerpt(excerpt: string): string {
  if (!excerpt) return "";
  // Strip leading ABOUT <COMPANY> / product-marketing blocks before role markers.
  let text = excerpt.replace(
    /^\s*ABOUT\s+[A-Z0-9][A-Z0-9 .&'-]{1,40}\b[\s\S]*?(?=(?:THE OPPORTUNITY|ABOUT THE ROLE|ABOUT THE TEAM|WHAT YOU.?LL DO|RESPONSIBILITIES|DAY-TO-DAY|We(?:'re| are) (?:looking|hiring)|is on the hunt for)\b)/i,
    "",
  );
  // If the whole excerpt is company ABOUT with no role section, drop it.
  if (/^\s*ABOUT\s+[A-Z0-9]/i.test(text) && !/\b(?:the opportunity|about the role|responsibilities|what you.?ll do|we(?:'re| are) looking for|is on the hunt)\b/i.test(text)) {
    return "";
  }
  const markers = [
    /the opportunity\s*:/i,
    /about the role\b/i,
    /about the team\b/i,
    /what you.?ll do\b/i,
    /what you will do\b/i,
    /responsibilities\b/i,
    /day-to-day\b/i,
    /ABOUT THE ROLE\b/,
    /\bis on the hunt for\b/i,
    /\bwe are looking for\b/i,
    /\bwe're looking for\b/i,
    /\bwe(?:'re| are) hiring\b/i,
  ];
  let best = -1;
  for (const re of markers) {
    const m = text.match(re);
    if (m && m.index != null) {
      if (best < 0 || m.index < best) best = m.index;
    }
  }
  if (best >= 40) return text.slice(best).trim();
  return text.trim();
}

/** Company culture / marketing / benefits / ABOUT — must not drive themes or jd_resp. */
export function isCultureOrBoilerplate(text: string): boolean {
  const s = flattenQuotes(text).toLowerCase();
  return (
    /^\s*about\s+[a-z0-9]/.test(s) ||
    /\babout\s+opslevel\b/.test(s) ||
    /\bhelps engineering teams bring\b/.test(s) ||
    /\bour catalog already holds\b/.test(s) ||
    /\blive our company values\b/.test(s) ||
    /\bour culture and values\b/.test(s) ||
    /\bwhether you'?re building\b/.test(s) ||
    /\bwe attract and retain\b/.test(s) ||
    /\bwe exist for the moments\b/.test(s) ||
    /\bwho we are\b/.test(s) ||
    /\babout us\b/.test(s) ||
    /\bour mission is\b/.test(s) ||
    /\bwe'?re on a mission to\b/.test(s) ||
    /\beliminate the tradeoff\b/.test(s) ||
    /\bbacked by\b/.test(s) ||
    /\bfortune 500\b/.test(s) ||
    /\bbenefits\b/.test(s) ||
    /\bperks\b/.test(s) ||
    /\b#oneteam\b/.test(s) ||
    /\btake your career to new heights\b/.test(s) ||
    /\bcompensation and incentives\b/.test(s) ||
    /\breturn on your career investment\b/.test(s) ||
    /\bcareer inflection point\b/.test(s) ||
    /\bmission-driven, exceptional folks\b/.test(s) ||
    /\bleave our clients better\b/.test(s) ||
    /\bproud to build\b/.test(s) ||
    /\bcreate a place where our people\b/.test(s) ||
    /\bworking at \w+ means\b/.test(s) ||
    /\bshaping an exciting\b/.test(s) ||
    /\bdefine the future of\b/.test(s)
  );
}

/** Hiring-pitch / team-composition lines — not this role's responsibilities. */
export function isHiringPitchOrTeamComposition(text: string): boolean {
  const s = flattenQuotes(text).trim();
  if (
    /\bwe(?:'re| are) looking for people who\b/i.test(s) ||
    /\bwe(?:'re| are) looking for .{0,60}\bfolks\b/i.test(s) ||
    /\bwe(?:'re| are) looking for candidates who\b/i.test(s) ||
    /\byou(?:'ll| will) join a team of\b/i.test(s) ||
    /\bif that'?s the standard you(?:'ve| have) been looking for\b/i.test(s) ||
    /\bnever settle\b/i.test(s) ||
    /\bthe work here is hard because the responsibility is real\b/i.test(s)
  ) {
    return true;
  }
  return false;
}

/**
 * Strip leading "The Opportunity: <title echo>" headers while keeping the real JD sentence
 * that often follows on the same line without a period.
 */
export function stripOpportunityHeader(text: string): string {
  return text
    .replace(
      /^the opportunity\s*:[^\n.?!]{0,120}?(?=\s+(?:we are looking|we're looking|you'?ll|you will|in this role|as a )\b)/i,
      "",
    )
    .replace(/^about the role\s*[:\-–]?\s*/i, "")
    .trim();
}

/** True when the sentence is ONLY a title/header echo, not role work. */
export function isTitleRestatement(text: string, jobTitle = ""): boolean {
  const s = stripOpportunityHeader(text.trim());
  if (!s) return true;
  // Header-only leftovers like "Senior Software Engineer II, Applied AI (Remote - USA / Canada)"
  if (s.length < 90 && jobTitle && norm(s).includes(norm(jobTitle).slice(0, 20))) return true;
  if (/^about the role\b/i.test(text.trim()) && s.length < 40) return true;
  return false;
}

/** Drop culture / ABOUT / hiring-pitch sentences from a body for theme/responsibility detection. */
export function roleFocusedText(body: string, jobTitle = ""): string {
  if (!body) return "";
  // Normalize "The Opportunity: Title ... We are looking" into usable role text.
  const normalized = stripOpportunityHeader(flattenQuotes(body));
  const parts = normalized.split(/(?<=[.!?])\s+/);
  const kept: string[] = [];
  for (const p of parts) {
    const cleaned = stripOpportunityHeader(p);
    if (!cleaned) continue;
    if (isCultureOrBoilerplate(cleaned)) continue;
    if (isHiringPitchOrTeamComposition(cleaned)) continue;
    if (isTitleRestatement(cleaned, jobTitle)) continue;
    kept.push(cleaned);
  }
  // Never fall back to raw ABOUT/marketing body — empty means unverified.
  return kept.join(" ").trim();
}

function inferRoleFamily(title: string, track: string | null): { family: string | null; sub: string | null } {
  const t = norm(title);
  if (/\bforward[\s-]?deployed\b/.test(t)) return { family: "forward_deployed", sub: "fde" };
  if (/\bapplied\s+ai\b|\bai\s+engineer\b/.test(t) && !/\bmachine\s+learning\b|\bml\s+engineer\b/.test(t)) {
    return { family: "ai_engineering", sub: "applied_ai" };
  }
  if (/\bmachine\s+learning\b|\bml\s+engineer\b|\bresearch\b/.test(t)) {
    return { family: "ml_engineering", sub: "research_or_classic_ml" };
  }
  if (/\bdata\s+platform\b|\blakehouse\b/.test(t)) return { family: "data_engineering", sub: "data_platform" };
  if (/\bdata\s+engineer\b|\betl\b/.test(t)) return { family: "data_engineering", sub: "data_engineer" };
  if (/\banalytics\s+engineer\b/.test(t)) return { family: "analytics_engineering", sub: "analytics" };
  if (/\bsolutions?\s+architect\b/.test(t)) return { family: "architecture", sub: "solutions" };
  if (/(?<!\bdata\s)\bplatform\s+engineer\b|\bsre\b|\bdevops\b/.test(t)) {
    return { family: "platform_engineering", sub: "platform" };
  }
  if (track) return { family: track, sub: null };
  return { family: null, sub: null };
}

function engVsResearch(title: string, excerpt: string): JobIntelligence["engineering_vs_research"] {
  const blob = `${title} ${excerpt}`.toLowerCase();
  const research = /\bresearch\b|\bpublications?\b|\bnovel\s+model|\btrain(?:ing)?\s+models?\b|\bphd\b/.test(blob);
  const applied =
    /\bproduction\b|\bdeploy\b|\bcustomers?\b|\bstakeholders?\b|\brag\b|\bintegrat(?:e|ion)\b|\bforward[\s-]?deployed\b|\bapplied\s+ai\b|\bai\s+agents?\b|\bagentic\s+systems?\b/.test(
      blob,
    );
  if (research && applied) return "mixed";
  if (research) return "research";
  if (applied) return "engineering";
  return "unknown";
}

function customerFacing(title: string, excerpt: string): boolean | null {
  const blob = `${title} ${excerpt}`.toLowerCase();
  // "customer-facing dashboards/metrics" is product UI — not an FDE/customer-facing role.
  if (/\bcustomer[\s-]facing\s+(?:dashboards?|metrics?|analytics|reporting|ui|portal)\b/.test(blob)) {
    return false;
  }
  if (
    /\bforward[\s-]?deployed\b|\bcustomer[\s-]facing\s+(?:role|engineer|engagement|deployment|work)\b|\bclient[\s-]facing\b|\bwork directly with\b.{0,40}\b(?:customers?|clients?|partners?|law firms?)\b/.test(
      blob,
    )
  ) {
    return true;
  }
  if (/\bstakeholders?\b|\bpartners?\b/.test(blob) && /\bforward[\s-]?deployed\b|\bdeployed\b/.test(blob)) {
    return true;
  }
  if (!excerpt || excerpt.length < 80) return null;
  return false;
}

function extractYears(excerpt: string): number | null {
  const m =
    excerpt.match(/(\d{1,2})\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:experience|exp)/i) ||
    excerpt.match(/(?:experience|exp)[:\s]+(\d{1,2})\+?\s*(?:years?|yrs?)/i);
  if (!m) return null;
  const n = Number(m[1]);
  return Number.isFinite(n) && n >= 0 && n <= 50 ? n : null;
}

const APPLIED_STACK = new Set(
  ["llm", "langchain", "langgraph", "rag", "mcp", "agents", "agent orchestration", "openai", "anthropic"].map(norm),
);

/**
 * Split technologies into required / preferred / optional using JD cue phrases.
 * Mentions without cues stay optional — never auto-required.
 */
function classifyTech(
  job: ApiJob,
  body: string,
  roleSub: string | null,
): {
  required: string[];
  preferred: string[];
  optional: string[];
  mentioned: string[];
  evidence: string[];
} {
  const techs = (job.technologies || []).map((t) => String(t));
  const lower = body.toLowerCase();
  const required: string[] = [];
  const preferred: string[] = [];
  const optional: string[] = [];
  const evidence: string[] = [];
  const mentioned = [...techs];
  // Elevate AI stack only for explicit applied-AI / FDE titles — not from culture copy in body.
  const elevateAiStack = roleSub === "applied_ai" || roleSub === "fde";

  for (const tech of techs) {
    const t = tech.toLowerCase();
    const esc = t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const reqRe = new RegExp(
      `(?:required|must\\s+have|requirements?)[^\\n.]{0,80}${esc}|${esc}[^\\n.]{0,40}(?:required|must\\s+have)`,
      "i",
    );
    const prefRe = new RegExp(
      `(?:preferred|nice\\s+to\\s+have|bonus|assets?)[^\\n.]{0,80}${esc}|${esc}[^\\n.]{0,40}(?:preferred|nice\\s+to\\s+have)`,
      "i",
    );
    if (reqRe.test(body)) {
      required.push(tech);
      evidence.push(`required_cue:${tech}`);
    } else if (prefRe.test(body)) {
      preferred.push(tech);
      evidence.push(`preferred_cue:${tech}`);
    } else if (elevateAiStack && APPLIED_STACK.has(norm(tech))) {
      preferred.push(tech);
      evidence.push(`title_stack_preferred:${tech}`);
    } else if (lower.includes(t)) {
      optional.push(tech);
    } else {
      optional.push(tech);
    }
  }
  return { required, preferred, optional, mentioned, evidence };
}

/**
 * Actual responsibility / requirement sentences for THIS role —
 * not title headers, culture copy, ABOUT blocks, or hiring pitches.
 */
export function responsibilitySnippets(body: string, jobTitle = ""): string[] {
  if (!body) return [];
  const out: string[] = [];
  // Strip Opportunity/title headers before sentence split so glued headers don't hide role text.
  const normalized = stripOpportunityHeader(flattenQuotes(body));
  const sentences = normalized.split(/(?<=[.!?])\s+/);
  for (const s of sentences) {
    const trimmed = stripOpportunityHeader(s.trim()).slice(0, 180);
    if (!trimmed || trimmed.length < 28) continue;
    if (isCultureOrBoilerplate(trimmed)) continue;
    if (isHiringPitchOrTeamComposition(trimmed)) continue;
    if (isTitleRestatement(trimmed, jobTitle)) continue;
    // Must look like role work / requirements for the candidate, not company marketing.
    const candidateFacing =
      /\b(?:you will|you'?ll|you'?re responsible|responsibilities include|day-to-day|in this role)\b/i.test(
        trimmed,
      ) ||
      /\bwe(?:'re| are) (?:looking for|hiring) (?:a|an)\b/i.test(trimmed) ||
      /\bis on the hunt for (?:a|an)\b/i.test(trimmed) ||
      /\bif you have (?:taken|built|shipped|designed|led)\b/i.test(trimmed) ||
      /\b(?:build|design|implement|deploy|own|partner|collaborate|automate|ship|operate|maintain)\b/i.test(trimmed);
    if (!candidateFacing) continue;
    // Reject pure hiring-pitch / mission fragments.
    if (
      /\b(?:naturally curious|have grit|eager to grow|master their craft|our purpose is to build a team)\b/i.test(
        trimmed,
      )
    ) {
      continue;
    }
    // Prefer concrete role work over pure "on the hunt for a <title>" lead-ins when both exist.
    out.push(trimmed);
    if (out.length >= 5) break;
  }
  // Prefer concrete work sentences ahead of "on the hunt / we're looking for a <title>" lead-ins.
  out.sort((a, b) => concreteResponsibilityScore(b) - concreteResponsibilityScore(a));
  return out;
}

function concreteResponsibilityScore(text: string): number {
  let s = 0;
  if (/\b(?:build|design|implement|deploy|ship|operate|maintain|automate|pipelines?)\b/i.test(text)) s += 3;
  if (/\b(?:llm|rag|agent|mcp|langgraph|langchain|spark|airflow|dbt|etl)\b/i.test(text)) s += 2;
  if (/\bif you have (?:taken|built|shipped)\b/i.test(text)) s += 2;
  if (/\bis on the hunt for\b/i.test(text)) s -= 2;
  if (/\bwe(?:'re| are) looking for (?:a|an)\b/i.test(text) && !/\bto (?:build|work|design|help)\b/i.test(text)) s -= 1;
  return s;
}

/**
 * Applied-AI cues that indicate the *role* does that work — not LLM spend tooling or culture LLMs.
 */
function hasAppliedAiRoleCue(roleText: string): boolean {
  const s = roleText.toLowerCase();
  if (/\b(?:llm|ai)\s*\/?\s*spend\b|\bcost .{0,30}\b(?:llm|ai)\b|\bai\/llm spend\b/.test(s)) {
    // Cost-engineering / FinOps around AI tools is not applied-AI product work.
    return /\bapplied\s+ai\b|\bagentic\s+systems?\b|\bbuild(?:ing)?\s+ai\s+agents?\b|\bai\s+engineering\b/.test(s);
  }
  return (
    /\bapplied\s+ai\b/.test(s) ||
    /\bagentic\s+systems?\b/.test(s) ||
    /\bbuild(?:ing)?\s+ai\s+agents?\b/.test(s) ||
    /\bai\s+agents?\s+that\b/.test(s) ||
    /\bai\s+engineering\b/.test(s) ||
    /\bllm-based\s+systems?\b/.test(s) ||
    /\blangchain\b/.test(s) ||
    /\blanggraph\b/.test(s) ||
    /\brag\b/.test(s) ||
    /\bmodel context protocol\b|\bmcp\b/.test(s)
  );
}

function detectThemes(
  title: string,
  roleText: string,
  role: { family: string | null; sub: string | null },
  tech: { required: string[]; preferred: string[]; mentioned: string[] },
  responsibilities: string[],
): { themes: ResponsibilityTheme[]; evidence: string[] } {
  const blob = roleText.toLowerCase();
  const themes = new Set<ResponsibilityTheme>();
  const evidence: string[] = [];

  const appliedCue = hasAppliedAiRoleCue(roleText);
  const researchCue =
    /\btrain(?:ing)?\s+models?\b|\bmodel\s+training\b|\bpublications?\b|\bphd\b|\bdeep\s+learning\b|\bscikit-learn\b/.test(
      blob,
    ) || (/\bresearch\b/.test(blob) && /\bmodel/.test(blob));
  // Strong DE work cues only — not storage/backend / "data infrastructure" org blurbs.
  const strongDeCue =
    /\bdata\s+pipelines?\b|\betl\b|\blakehouse\b|\bspark\b|\bairflow\b|\bdbt\b|\bdata\s+warehouse\b|\bdelta\s+lake\b|\bdata\s+availability\b|\banalytics\s+(?:and\s+)?reporting infrastructure\b/.test(
      blob,
    );
  const isDeTitle = role.family === "data_engineering";
  // Forward-deployed / customer-facing ROLE — not "customer-facing dashboards".
  const fdeCue =
    /\bforward[\s-]?deployed\b/.test(blob) ||
    /\bwork directly with\b.{0,40}\b(?:customers?|clients?|partners?|law firms?)\b/.test(blob) ||
    /\bcustomer[\s-]facing\s+(?:role|engineer|engagement|deployment|work)\b/.test(blob);
  const platformCue =
    /(?<!\bdata\s)\bplatform\s+engineer\b|\bsre\b|\bdevops\b/.test(norm(title) + " " + blob) ||
    role.family === "platform_engineering";
  const analyticsCue = /\banalytics\s+engineer\b|\breporting infrastructure\b/.test(blob);
  // Online storage / managed OLTP / backend storage ≠ data engineering.
  const storageBackendOnly =
    /\b(?:online\s+storage|managed\s+databases?|oltp\s+storage|storage\s+systems?)\b/.test(blob) &&
    !strongDeCue;

  // Do NOT claim applied_ai from title alone — need role-text cue or real responsibility evidence.
  // Company ABOUT / empty role text must not invent applied_ai.
  if (roleText.trim() && appliedCue) {
    themes.add("applied_ai");
    evidence.push("jd_applied_ai_cues");
  } else if (role.sub === "applied_ai" && responsibilities.some((r) => hasAppliedAiRoleCue(r))) {
    themes.add("applied_ai");
    evidence.push("responsibility_applied_ai");
  }

  if (researchCue || (role.sub === "research_or_classic_ml" && researchCue)) {
    themes.add("research_ml");
    evidence.push(researchCue ? "jd_research_ml_cues" : "title_research_ml");
  } else if (role.sub === "research_or_classic_ml" && /machine\s+learning|ml\s+engineer/i.test(title)) {
    // Title ML engineer without JD body: keep as research_ml with title evidence only when title is explicit.
    themes.add("research_ml");
    evidence.push("title_research_ml");
  }

  if (isDeTitle) {
    themes.add("data_engineering");
    evidence.push(strongDeCue ? "jd_data_engineering_cues" : "title_data_engineering");
  } else if (strongDeCue && !storageBackendOnly) {
    themes.add("data_engineering");
    evidence.push("jd_data_engineering_cues");
  }

  if (fdeCue || role.family === "forward_deployed") {
    themes.add("forward_deployed");
    evidence.push(fdeCue ? "jd_fde_cues" : "title_fde");
  }

  if (platformCue && !themes.has("data_engineering")) {
    themes.add("platform");
    evidence.push("jd_or_title_platform");
  }
  if (analyticsCue || role.sub === "analytics") {
    themes.add("analytics");
    evidence.push(analyticsCue ? "jd_analytics_cues" : "title_analytics");
  }
  if (/\bbackend\b|\bsoftware\s+engineer\b|\bsoftware\s+developer\b/.test(norm(title)) && !themes.size) {
    themes.add("backend");
  }

  // Preferred applied stack reinforces applied_ai only with role-text applied cues (not title-alone).
  const scored = [...tech.required, ...tech.preferred].map(norm);
  if (scored.some((t) => APPLIED_STACK.has(t)) && appliedCue) {
    themes.add("applied_ai");
    if (!evidence.includes("jd_applied_ai_cues")) evidence.push("preferred_applied_stack");
  }
  void tech.mentioned;

  return { themes: [...themes], evidence };
}

export function deriveJobIntelligence(job: ApiJob): JobIntelligence {
  const rawExcerpt = job.description_excerpt || "";
  const body = workingExcerpt(rawExcerpt);
  const roleText = roleFocusedText(body, job.title || "");
  const role = inferRoleFamily(job.title || "", job.track);
  const tech = classifyTech(job, roleText || body, role.sub);
  const ownership: string[] = [];
  if (/\bown(?:ership|er)?\b|\bend[\s-]to[\s-]end\b|\blead\b/i.test(`${job.title} ${roleText}`)) {
    ownership.push("ownership_language");
  }
  const responsibilities = responsibilitySnippets(roleText || body, job.title || "");
  const themes = detectThemes(job.title || "", roleText, role, tech, responsibilities);
  const scored = [...tech.required, ...tech.preferred];
  return {
    role_family: role.family,
    role_subfamily: role.sub,
    engineering_vs_research: engVsResearch(job.title || "", roleText),
    customer_facing: customerFacing(job.title || "", roleText),
    required_technologies: tech.required,
    preferred_technologies: tech.preferred,
    optional_technologies: tech.optional,
    mentioned_technologies: tech.mentioned,
    scored_technologies: scored,
    experience_years_min: extractYears(roleText) ?? extractYears(rawExcerpt),
    ownership_signals: ownership,
    responsibilities,
    responsibility_themes: themes.themes,
    theme_evidence: themes.evidence,
    working_excerpt: (roleText || body).slice(0, 900),
    evidence: [
      `fingerprint:${fingerprint(job)}`,
      `role_family:${role.family || "unknown"}`,
      ...tech.evidence.slice(0, 6),
      ...themes.evidence.slice(0, 4),
    ],
    content_fingerprint: fingerprint(job),
  };
}
