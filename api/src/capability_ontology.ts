/**
 * In-repo capability ontology (Phase 4). Weighted directional transfers — not identity.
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

function canon(s: string): string {
  return s.trim().toLowerCase().replace(/_/g, " ").replace(/\s+/g, " ");
}

export function transferSupport(
  profileSkills: string[],
  jobTech: string[],
): { score: number; evidence: string[] } {
  const profile = new Set(profileSkills.map(canon).filter(Boolean));
  const job = new Set(jobTech.map(canon).filter(Boolean));
  if (!profile.size || !job.size) return { score: 0, evidence: [] };

  let best = 0;
  const evidence: string[] = [];
  for (const edge of doc.transfers || []) {
    const from = canon(edge.from);
    const to = canon(edge.to);
    if (profile.has(from) && job.has(to)) {
      best = Math.max(best, Number(edge.weight) || 0);
      if (evidence.length < 4) evidence.push(`${from}→${to}:${edge.weight}`);
    }
  }
  // Direct overlap counts as full technical support for that skill.
  let direct = 0;
  for (const s of profile) if (job.has(s)) direct += 1;
  const directScore = Math.min(1, direct / Math.max(1, Math.min(4, profile.size)));
  const score = Math.max(directScore, best * 0.85);
  return { score, evidence };
}

export function isExplicitNonTransfer(fromSkill: string, toSkill: string): boolean {
  const a = canon(fromSkill);
  const b = canon(toSkill);
  return (doc.non_transfers || []).some((e) => canon(e.from) === a && canon(e.to) === b);
}
