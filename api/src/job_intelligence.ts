/**
 * Deterministic job intelligence derived from title/track/technologies/excerpt.
 * Request-time only — does not grow the Worker snapshot. Treat JD text as untrusted data.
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
  /** Required + preferred only — use for ontology transfer evidence. */
  scored_technologies: string[];
  experience_years_min: number | null;
  ownership_signals: string[];
  responsibilities: string[];
  /** Themes evidenced from JD excerpt / title (not title-token alone). */
  responsibility_themes: ResponsibilityTheme[];
  theme_evidence: string[];
  /** Body text used for cues after stripping leading company boilerplate when possible. */
  working_excerpt: string;
  evidence: string[];
  content_fingerprint: string;
}

function norm(s: string): string {
  return s.trim().toLowerCase().replace(/\s+/g, " ");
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
  const markers = [
    /the opportunity\s*:/i,
    /about the role\b/i,
    /about the team\b/i,
    /what you.?ll do\b/i,
    /what you will do\b/i,
    /responsibilities\b/i,
    /day-to-day\b/i,
    /ABOUT THE ROLE\b/,
  ];
  let best = -1;
  for (const re of markers) {
    const m = excerpt.match(re);
    if (m && m.index != null && (best < 0 || m.index < best || best < 0)) {
      // Prefer the earliest substantive marker after ~80 chars of fluff when present.
      if (best < 0 || m.index < best) best = m.index;
    }
  }
  if (best >= 40) return excerpt.slice(best).trim();
  return excerpt.trim();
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
    /\bproduction\b|\bdeploy\b|\bcustomers?\b|\bstakeholders?\b|\brag\b|\bintegrat(?:e|ion)\b|\bforward[\s-]?deployed\b|\bapplied\s+ai\b|\bai\s+agents?\b|\bagentic\b/.test(
      blob,
    );
  if (research && applied) return "mixed";
  if (research) return "research";
  if (applied) return "engineering";
  return "unknown";
}

function customerFacing(title: string, excerpt: string): boolean | null {
  const blob = `${title} ${excerpt}`.toLowerCase();
  if (
    /\bforward[\s-]?deployed\b|\bcustomer[\s-]facing\b|\bclient[\s-]facing\b|\bstakeholders?\b|\bpartners?\b|\bwork directly with\b/.test(
      blob,
    )
  ) {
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
 * Title/subfamily Applied AI may elevate known AI-stack tags to preferred (not required).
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
  const elevateAiStack =
    roleSub === "applied_ai" ||
    roleSub === "fde" ||
    /\bapplied\s+ai\b|\bagentic\s+systems?\b|\bbuild(?:ing)?\s+ai\s+agents?\b|\bai\s+agents?\s+that\b/i.test(
      `${job.title} ${body}`,
    );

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

function responsibilitySnippets(body: string): string[] {
  if (!body) return [];
  const out: string[] = [];
  const sentences = body.split(/(?<=[.!?])\s+/);
  for (const s of sentences) {
    if (
      /\b(?:you will|you'll|responsibilit|build|deploy|partner|own|design|implement|collaborate|automate|pipelines?)\b/i.test(
        s,
      )
    ) {
      const trimmed = s.trim().slice(0, 180);
      // Skip pure company marketing sentences.
      if (/\b(?:we exist for|who we are|about us|backed by|fortune 500)\b/i.test(trimmed) && trimmed.length < 120) {
        continue;
      }
      out.push(trimmed);
    }
    if (out.length >= 5) break;
  }
  return out;
}

function detectThemes(
  title: string,
  body: string,
  role: { family: string | null; sub: string | null },
  tech: { required: string[]; preferred: string[]; mentioned: string[] },
): { themes: ResponsibilityTheme[]; evidence: string[] } {
  const blob = `${title}\n${body}`.toLowerCase();
  const themes = new Set<ResponsibilityTheme>();
  const evidence: string[] = [];

  // Require concrete applied-AI product work — not marketing ("AI agents worldwide") or bare "agentic data tools".
  const appliedCue =
    /\bapplied\s+ai\b|\bagentic\s+systems?\b|\bbuild(?:ing)?\s+ai\s+agents?\b|\bai\s+agents?\s+that\b|\brag\b|\blangchain\b|\blanggraph\b|\bllm(?:s)?\b|\bmcp\b|\bin-?console copilot\b|\bcopilot\b/.test(
      blob,
    );
  const researchCue =
    /\btrain(?:ing)?\s+models?\b|\bmodel\s+training\b|\bresearch\b|\bpublications?\b|\bphd\b|\bdeep\s+learning\b|\bscikit-learn\b/.test(
      blob,
    );
  const deCue =
    /\bdata\s+pipelines?\b|\betl\b|\blakehouse\b|\bspark\b|\bairflow\b|\bdbt\b|\bdata\s+warehouse\b|\bdelta\s+lake\b|\banalytics\s+(?:and\s+)?reporting\b|\bdata\s+infrastructure\b/.test(
      blob,
    );
  const fdeCue =
    /\bforward[\s-]?deployed\b|\bwork directly with\b.{0,40}\b(?:customers?|clients?|partners?|law firms?)\b|\bcustomer[\s-]facing\b/.test(
      blob,
    );
  const platformCue = /(?<!\bdata\s)\bplatform\s+engineer\b|\bsre\b|\bdevops\b|\bkubernetes\b.{0,40}\binfrastructure\b/.test(blob);
  const analyticsCue = /\banalytics\s+engineer\b|\bbi\b|\breporting infrastructure\b/.test(blob);

  if (appliedCue || role.sub === "applied_ai") {
    themes.add("applied_ai");
    evidence.push(appliedCue ? "jd_applied_ai_cues" : "title_applied_ai");
  }
  // "advances in AI" marketing alone is NOT enough — require stronger cues above.
  if (researchCue || role.sub === "research_or_classic_ml") {
    // If applied cues dominate and research is only incidental, still mark research when model-training language present.
    themes.add("research_ml");
    evidence.push(researchCue ? "jd_research_ml_cues" : "title_research_ml");
  }
  if (deCue || role.family === "data_engineering") {
    themes.add("data_engineering");
    evidence.push(deCue ? "jd_data_engineering_cues" : "title_data_engineering");
  }
  if (fdeCue || role.family === "forward_deployed") {
    themes.add("forward_deployed");
    evidence.push(fdeCue ? "jd_fde_cues" : "title_fde");
  }
  if (platformCue && !themes.has("data_engineering")) {
    themes.add("platform");
    evidence.push("jd_or_title_platform");
  }
  if (analyticsCue) {
    themes.add("analytics");
    evidence.push("jd_analytics_cues");
  }
  if (/\bbackend\b|\bsoftware\s+engineer\b/.test(norm(title)) && !themes.size) {
    themes.add("backend");
  }

  // Tech-stack reinforcement: required/preferred applied stack strengthens applied_ai
  // only when title/JD already points at applied-AI or FDE-with-applied-cues — not tag-only.
  const scored = [...tech.required, ...tech.preferred].map(norm);
  if (
    scored.some((t) => APPLIED_STACK.has(t)) &&
    (appliedCue ||
      role.sub === "applied_ai" ||
      role.sub === "fde" ||
      /\bapplied\s+ai\b|\bforward[\s-]?deployed\b/i.test(title))
  ) {
    themes.add("applied_ai");
    if (!evidence.includes("jd_applied_ai_cues") && !evidence.includes("title_applied_ai")) {
      evidence.push("preferred_applied_stack");
    }
  }
  // Mentioned-only ML tag does NOT create research_ml or applied_ai by itself.
  void tech.mentioned;

  return { themes: [...themes], evidence };
}

export function deriveJobIntelligence(job: ApiJob): JobIntelligence {
  const rawExcerpt = job.description_excerpt || "";
  const body = workingExcerpt(rawExcerpt);
  const role = inferRoleFamily(job.title || "", job.track);
  const tech = classifyTech(job, body, role.sub);
  const ownership: string[] = [];
  if (/\bown(?:ership|er)?\b|\bend[\s-]to[\s-]end\b|\blead\b/i.test(`${job.title} ${body}`)) {
    ownership.push("ownership_language");
  }
  const themes = detectThemes(job.title || "", body, role, tech);
  const scored = [...tech.required, ...tech.preferred];
  return {
    role_family: role.family,
    role_subfamily: role.sub,
    engineering_vs_research: engVsResearch(job.title || "", body),
    customer_facing: customerFacing(job.title || "", body),
    required_technologies: tech.required,
    preferred_technologies: tech.preferred,
    optional_technologies: tech.optional,
    mentioned_technologies: tech.mentioned,
    scored_technologies: scored,
    experience_years_min: extractYears(body) ?? extractYears(rawExcerpt),
    ownership_signals: ownership,
    responsibilities: responsibilitySnippets(body),
    responsibility_themes: themes.themes,
    theme_evidence: themes.evidence,
    working_excerpt: body.slice(0, 900),
    evidence: [
      `fingerprint:${fingerprint(job)}`,
      `role_family:${role.family || "unknown"}`,
      ...tech.evidence.slice(0, 6),
      ...themes.evidence.slice(0, 4),
    ],
    content_fingerprint: fingerprint(job),
  };
}
