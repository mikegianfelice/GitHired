/**
 * Deterministic job intelligence derived from title/track/technologies/excerpt.
 * Request-time only — does not grow the Worker snapshot. Treat JD text as untrusted data.
 */
import type { ApiJob } from "./types";

export interface JobIntelligence {
  role_family: string | null;
  role_subfamily: string | null;
  engineering_vs_research: "engineering" | "research" | "mixed" | "unknown";
  customer_facing: boolean | null;
  required_technologies: string[];
  preferred_technologies: string[];
  optional_technologies: string[];
  mentioned_technologies: string[];
  experience_years_min: number | null;
  ownership_signals: string[];
  responsibilities: string[];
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
    /\bproduction\b|\bdeploy\b|\bcustomers?\b|\bstakeholders?\b|\brag\b|\bintegrat(?:e|ion)\b|\bforward[\s-]?deployed\b|\bapplied\s+ai\b/.test(
      blob,
    );
  if (research && applied) return "mixed";
  if (research) return "research";
  if (applied) return "engineering";
  return "unknown";
}

function customerFacing(title: string, excerpt: string): boolean | null {
  const blob = `${title} ${excerpt}`.toLowerCase();
  if (/\bforward[\s-]?deployed\b|\bcustomer[\s-]facing\b|\bclient[\s-]facing\b|\bstakeholders?\b|\bpartners?\b/.test(blob)) {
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

/**
 * Split technologies into required / preferred / optional using JD cue phrases.
 * Mentions without cues stay in mentioned_technologies only — never auto-required.
 */
function classifyTech(job: ApiJob): {
  required: string[];
  preferred: string[];
  optional: string[];
  mentioned: string[];
  evidence: string[];
} {
  const techs = (job.technologies || []).map((t) => String(t));
  const excerpt = job.description_excerpt || "";
  const lower = excerpt.toLowerCase();
  const required: string[] = [];
  const preferred: string[] = [];
  const optional: string[] = [];
  const evidence: string[] = [];
  const mentioned = [...techs];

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
    if (reqRe.test(excerpt)) {
      required.push(tech);
      evidence.push(`required_cue:${tech}`);
    } else if (prefRe.test(excerpt)) {
      preferred.push(tech);
      evidence.push(`preferred_cue:${tech}`);
    } else if (lower.includes(t)) {
      // Mentioned in excerpt without requirement cue — optional signal only.
      optional.push(tech);
    } else {
      // Tag-only; keep as mentioned, not required.
      optional.push(tech);
    }
  }
  return { required, preferred, optional, mentioned, evidence };
}

function responsibilitySnippets(excerpt: string): string[] {
  if (!excerpt) return [];
  const out: string[] = [];
  const sentences = excerpt.split(/(?<=[.!?])\s+/);
  for (const s of sentences) {
    if (
      /\b(?:you will|you'll|responsibilit|build|deploy|partner|own|design|implement|collaborate)\b/i.test(
        s,
      )
    ) {
      out.push(s.trim().slice(0, 180));
    }
    if (out.length >= 4) break;
  }
  return out;
}

export function deriveJobIntelligence(job: ApiJob): JobIntelligence {
  const excerpt = job.description_excerpt || "";
  const role = inferRoleFamily(job.title || "", job.track);
  const tech = classifyTech(job);
  const ownership: string[] = [];
  if (/\bown(?:ership|er)?\b|\bend[\s-]to[\s-]end\b|\blead\b/i.test(`${job.title} ${excerpt}`)) {
    ownership.push("ownership_language");
  }
  return {
    role_family: role.family,
    role_subfamily: role.sub,
    engineering_vs_research: engVsResearch(job.title || "", excerpt),
    customer_facing: customerFacing(job.title || "", excerpt),
    required_technologies: tech.required,
    preferred_technologies: tech.preferred,
    optional_technologies: tech.optional,
    mentioned_technologies: tech.mentioned,
    experience_years_min: extractYears(excerpt),
    ownership_signals: ownership,
    responsibilities: responsibilitySnippets(excerpt),
    evidence: [
      `fingerprint:${fingerprint(job)}`,
      `role_family:${role.family || "unknown"}`,
      ...tech.evidence.slice(0, 6),
    ],
    content_fingerprint: fingerprint(job),
  };
}
