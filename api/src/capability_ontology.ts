/**
 * In-repo capability ontology (Phase 4). Weighted directional transfers — not identity.
 * Transfer evidence is only surfaced when the JOB requires or prefers the target capability.
 * Weak edges (weight < 0.5) never appear as positive/transferable evidence.
 */
import ontologyJson from "../data/capability_ontology.json";

export interface TransferEdge {
  from: string;
  to: string;
  weight: number;
  direction?: string;
  note?: string;
}

interface OntologyDoc {
  transfers: TransferEdge[];
  non_transfers?: TransferEdge[];
}

const doc = ontologyJson as OntologyDoc;

/** Minimum edge weight to surface as transferable / positive evidence. */
export const EVIDENCE_WEIGHT_MIN = 0.5;

function canon(s: string): string {
  return s.trim().toLowerCase().replace(/_/g, " ").replace(/\s+/g, " ");
}

export interface TransferSupportResult {
  /** 0–1 technical support from direct overlap + eligible transfers. */
  score: number;
  /** Transfer edges eligible for explanations (required/preferred target, weight ≥ threshold). */
  evidence: string[];
  /** Direct skill overlaps (not transfers). */
  direct_hits: string[];
}

/**
 * @param profileSkills candidate skills
 * @param jobScoredTech technologies the job requires or prefers (NOT mentioned-only)
 * @param jobMentionedTech optional broader tech list for weak direct-overlap scoring only
 */
export function transferSupport(
  profileSkills: string[],
  jobScoredTech: string[],
  jobMentionedTech: string[] = [],
): TransferSupportResult {
  const profile = new Set(profileSkills.map(canon).filter(Boolean));
  const scored = new Set(jobScoredTech.map(canon).filter(Boolean));
  const mentioned = new Set(
    [...jobScoredTech, ...jobMentionedTech].map(canon).filter(Boolean),
  );
  if (!profile.size || !mentioned.size) {
    return { score: 0, evidence: [], direct_hits: [] };
  }

  const directHits: string[] = [];
  for (const s of profile) {
    if (mentioned.has(s)) directHits.push(s);
  }
  // Prefer direct hits against required/preferred when scoring.
  let scoredDirect = 0;
  for (const s of profile) if (scored.has(s)) scoredDirect += 1;
  let mentionedDirect = 0;
  for (const s of profile) if (mentioned.has(s) && !scored.has(s)) mentionedDirect += 1;
  const directScore = Math.min(
    1,
    (scoredDirect + 0.35 * mentionedDirect) / Math.max(1, Math.min(4, profile.size)),
  );

  let bestTransfer = 0;
  const evidence: string[] = [];
  for (const edge of doc.transfers || []) {
    const from = canon(edge.from);
    const to = canon(edge.to);
    const weight = Number(edge.weight) || 0;
    if (!profile.has(from)) continue;
    // Spec: transfers only count when the job actually requires or prefers the target.
    if (!scored.has(to)) continue;
    if (isExplicitNonTransfer(from, to)) continue;
    bestTransfer = Math.max(bestTransfer, weight);
    if (weight >= EVIDENCE_WEIGHT_MIN && evidence.length < 4) {
      evidence.push(`${from}→${to}:${weight}`);
    }
  }

  const transferScore = bestTransfer >= EVIDENCE_WEIGHT_MIN ? bestTransfer * 0.85 : bestTransfer * 0.35;
  const score = Math.max(directScore, transferScore);
  return { score, evidence, direct_hits: directHits };
}

export function isExplicitNonTransfer(fromSkill: string, toSkill: string): boolean {
  const a = canon(fromSkill);
  const b = canon(toSkill);
  return (doc.non_transfers || []).some((e) => canon(e.from) === a && canon(e.to) === b);
}
