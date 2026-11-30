# Quality prototype study (eval-only)

Generated: 2026-11-30T15:02:14.259Z

Production `api/src/match.ts` / `match_contextual.ts` unchanged vs bb14cb6. Legacy stays default.

## Prototypes

| Name | Change |
|------|--------|
| eval_proto_seniority_calibrated | Infer want-seniority from years when omitted; title I/II/III/Jr; cap junior↔senior+ |
| eval_proto_seniority_union | Legacy∪contextual pool then seniority calibration (surfaces juniors legacy finds) |
| eval_proto_domain_career | capability_domains substring cues; `not X` career_direction demotes |
| eval_proto_desaturate | Cap tech when required_tech_unspecified; soft 0.72 demo; unverified resp |
| eval_proto_quality_stack | Fixed stack: seniority_union → domain_career → desaturate |

## Quality suite macros

| Method | Metrics |
|--------|---------|
| legacy | P@5=0.2222 NDCG@10=0.6272 NDCG@5=0.5808 P@10=0.1889 |
| contextual | P@5=0.1417 NDCG@10=0.4238 NDCG@5=0.3967 P@10=0.1250 |
| eval_proto_seniority_calibrated | P@5=0.1417 NDCG@10=0.4911 NDCG@5=0.4290 P@10=0.1417 |
| eval_proto_seniority_union | P@5=0.1417 NDCG@10=0.4911 NDCG@5=0.4290 P@10=0.1417 |
| eval_proto_domain_career | P@5=0.2083 NDCG@10=0.4568 NDCG@5=0.4568 P@10=0.1250 |
| eval_proto_desaturate | P@5=0.1417 NDCG@10=0.3759 NDCG@5=0.3482 P@10=0.1250 |
| eval_proto_quality_stack | P@5=0.2083 NDCG@10=0.4621 NDCG@5=0.4104 P@10=0.1583 |

## Existing outside-holdout dev macros

| Method | Metrics |
|--------|---------|
| legacy | P@5=0.7667 NDCG@10=0.7482 NDCG@5=0.7618 P@10=0.7667 |
| contextual | P@5=0.6542 NDCG@10=0.6655 NDCG@5=0.6602 P@10=0.6756 |
| eval_proto_seniority_calibrated | P@5=0.6042 NDCG@10=0.6441 NDCG@5=0.5961 P@10=0.6756 |
| eval_proto_seniority_union | P@5=0.6042 NDCG@10=0.6441 NDCG@5=0.5961 P@10=0.6756 |
| eval_proto_domain_career | P@5=0.6042 NDCG@10=0.6441 NDCG@5=0.5961 P@10=0.6756 |
| eval_proto_desaturate | P@5=0.6042 NDCG@10=0.6441 NDCG@5=0.5961 P@10=0.6756 |
| eval_proto_quality_stack | P@5=0.6042 NDCG@10=0.6441 NDCG@5=0.5961 P@10=0.6756 |

## Holdout frozen check (not used for tuning)

Baseline legacy: P@5=0.47916666666666674 NDCG@10=0.7339111696296984
Baseline contextual: P@5=0.4333333333333334 NDCG@10=0.7867423888215108

| Method | P@5 | NDCG@10 | Gate vs legacy |
|--------|-----|---------|----------------|
| legacy | 0.4792 | 0.7339 | passes=false Δndcg=0.0000 Δp5=0.0000 |
| contextual | 0.4333 | 0.7867 | passes=false Δndcg=0.0528 Δp5=-0.0458 |
| eval_proto_seniority_calibrated | 0.4333 | 0.8142 | passes=false Δndcg=0.0803 Δp5=-0.0458 |
| eval_proto_seniority_union | 0.4333 | 0.8029 | passes=false Δndcg=0.0690 Δp5=-0.0458 |
| eval_proto_domain_career | 0.4333 | 0.7907 | passes=false Δndcg=0.0568 Δp5=-0.0458 |
| eval_proto_desaturate | 0.3833 | 0.7403 | passes=false Δndcg=0.0064 Δp5=-0.0958 |
| eval_proto_quality_stack | 0.3500 | 0.7399 | passes=false Δndcg=0.0059 Δp5=-0.1292 |

## Recommendation

{
  "keep_production_default_legacy": true,
  "any_prototype_passes_ship_gate": false,
  "note": "No prototype passes the ship gate vs legacy on frozen holdout. Keep legacy default. Eval-only prototypes are worth keeping for junior/security probes.",
  "best_dev_signal": "eval_proto_seniority_union / eval_proto_quality_stack for junior separation; eval_proto_domain_career for security/not-LLM"
}

## Qualitative (full 547-job live snapshot)

### Junior (`m_junior_swe`)
- PointClickCare Jr SRE: legacy **#1**, contextual **#24**, seniority_union/stack **#17**.
- Contextual top-25 had **15** senior+/manager titles; stack reduced to **11** and promoted Affirm Software Engineer I roles into top 5.
- DoorDash Entry-Level is `work_arrangement=unspecified` → dropped by remote/hybrid hard filter (arrangement ablation: 142/547 unknown/unspecified on live). Not a ranking-weight issue.

### Junior years=1 seniority omitted
- PCC Jr: contextual **outside top 25**, seniority_union **#10**, stack **#9** (years→junior inference helps via union with legacy).
- Contextual top-25 still **22** senior+ titles; stack **17**. Better than raw contextual, still weaker than legacy at surfacing juniors.

### Security (`capability_domains: ["security"]`)
- Contextual top1 = Super.com Senior SWE Security (good). Tailscale/Render Security titles were **outside top 25** for both legacy and contextual (role-family gate / shortlist), so post-hoc prototypes cannot promote them.
- Stack pulled Okta Security Engineering into top 5; domain cue helps **within** the shortlist but cannot invent candidates the Stage-A gate dropped.

### Negative career_direction (`not LLM`)
- Wrapbook Applied AI remained **#1** under contextual and stack — demotion applied but insufficient vs other high components. Spellbook FDE not in top 25 for this backend-preferring profile.

### Arrangement ablation (measure only)
- Live unknown/unspecified arrangements: **142/547**. Production filter unchanged.

