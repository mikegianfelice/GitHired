# Ranking architecture study (holdout + dev)

Generated: 2026-11-30T12:19:55.606Z

**Production default remains `ranking_mode=legacy`.** Eval-only fusion architectures; production `matchProfile` / `matchProfileContextual` scoring unchanged.

## Pre-declared hyperparameters

```json
{
  "blend_legacy_weight": 0.42,
  "rrf_k": 60,
  "confidence_midpoint": 0.55,
  "confidence_legacy_floor": 0.35,
  "union_pool": 30,
  "evidence_unknown_penalty": 0.07,
  "evidence_gap_penalty": 0.1,
  "evidence_unverified_resp_penalty": 0.06,
  "limit": 25
}
```

## Holdout macros

| Architecture | NDCG@5 | NDCG@10 | P@1 | P@3 | P@5 | P@10 | Recall@50 | Ship gate | p50/p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|
| legacy | 0.6640 | 0.7339 | 0.6667 | 0.5278 | 0.4792 | 0.3733 | 0.9792 | n/a (baseline) | 8.9 / 12.2 |
| contextual | 0.6998 | 0.7867 | 0.8333 | 0.5278 | 0.4333 | 0.3664 | 1.0000 | FAIL | 8.7 / 11.8 |
| calibrated_blend | 0.6635 | 0.7694 | 0.7500 | 0.4722 | 0.4333 | 0.3747 | 1.0000 | FAIL | 8.6 / 11.8 |
| rrf | 0.4626 | 0.5754 | 0.4167 | 0.3611 | 0.3667 | 0.3164 | 1.0000 | FAIL | 8.5 / 11.5 |
| confidence_adaptive | 0.6693 | 0.7515 | 0.6667 | 0.5000 | 0.4500 | 0.3581 | 1.0000 | FAIL | 8.5 / 11.8 |
| union_rerank | 0.7007 | 0.7935 | 0.7500 | 0.5556 | 0.4500 | 0.3747 | 1.0000 | FAIL | 8.5 / 11.4 |
| evidence_penalty | 0.4832 | 0.6010 | 0.5000 | 0.3611 | 0.3667 | 0.3247 | 1.0000 | FAIL | 8.6 / 11.6 |
| unknown_cautious | 0.4820 | 0.5943 | 0.5000 | 0.3333 | 0.3500 | 0.3247 | 1.0000 | FAIL | 8.4 / 11.3 |

LLM inference cost: **$0** for all methods (deterministic CPU).

## Recommendation

No evaluated architecture passes the unchanged ship gate on holdout (NDCG@10 win AND P@5 not lose vs legacy). Do not deploy any as the production default. Contextual remains a recommended explicit opt-in for rich profiles only.

No winner for default promotion.

## P@5 regression error analysis (contextual vs legacy)

Category counts (primary):

- **responsibility_alignment**: 8
- **insufficient_evidence**: 3

Total failure events: 11

| Kind | Persona | Job | Label | L/C scores | Primary | Why |
|---|---|---|---:|---|---|---|
| entered_contextual_top5_unlabeled_or_irrelevant | specialized_databricks | Samsara / Software Engineer - Data Platform (`39b3bab11e3834e8`) | ∅ | 89/76 | insufficient_evidence | Unlabeled on holdout; entered contextual top-5 and displaced a labeled relevant (contributes to P@5 drop as non-relevant under eval rules). |
| entered_contextual_top5_unlabeled_or_irrelevant | specialized_databricks | Aduna Global / Senior Data Engineer / Ingénieur(e) de données senior (`64a9ae9a1afc8e2f`) | ∅ | 90/76 | responsibility_alignment | Unlabeled on holdout; entered contextual top-5 and displaced a labeled relevant (contributes to P@5 drop as non-relevant under eval rules). |
| relevant_left_contextual_top5 | specialized_databricks | Clutch Technologies Inc. / Senior Data Engineer (`934daed08a238442`) | 2 | 90/72 | responsibility_alignment | Holdout-relevant (rel=2) was in legacy top-5 but not contextual top-5. |
| entered_contextual_top5_unlabeled_or_irrelevant | audit_ontario_de_ai | Questrade / Senior Data Engineer (`0f8552aec3dbfa77`) | ∅ | 90/80 | insufficient_evidence | Unlabeled on holdout; entered contextual top-5 and displaced a labeled relevant (contributes to P@5 drop as non-relevant under eval rules). |
| relevant_left_contextual_top5 | audit_ontario_de_ai | Samsara / Data Engineer (`4898e8f424cbbd74`) | 2 | 90/76 | responsibility_alignment | Holdout-relevant (rel=2) was in legacy top-5 but not contextual top-5. |
| relevant_left_contextual_top5 | audit_ontario_de_ai | Loopio / Data Engineer (`9a364d8fef5972a0`) | 2 | 90/76 | responsibility_alignment | Holdout-relevant (rel=2) was in legacy top-5 but not contextual top-5. |
| entered_contextual_top5_unlabeled_or_irrelevant | enterprise_data_consulting | Questrade / Senior Data Engineer (`0f8552aec3dbfa77`) | ∅ | 90/82 | insufficient_evidence | Unlabeled on holdout; entered contextual top-5 and displaced a labeled relevant (contributes to P@5 drop as non-relevant under eval rules). |
| entered_contextual_top5_unlabeled_or_irrelevant | enterprise_data_consulting | ClickHouse / Senior Software Engineer - Integrations - AI/ML (`6c7833976aeb7d6a`) | ∅ | 63/80 | responsibility_alignment | Unlabeled on holdout; entered contextual top-5 and displaced a labeled relevant (contributes to P@5 drop as non-relevant under eval rules). |
| entered_contextual_top5_unlabeled_or_irrelevant | enterprise_data_consulting | RAVL / Principal Data Engineer (`bebb22bc13e1007a`) | ∅ | null/79 | responsibility_alignment | Unlabeled on holdout; entered contextual top-5 and displaced a labeled relevant (contributes to P@5 drop as non-relevant under eval rules). |
| entered_contextual_top5_unlabeled_or_irrelevant | enterprise_data_consulting | RAVL / AI Solutions Architect (Senior and Principal) (`fb8dfbd8848f9a02`) | ∅ | 67/78 | responsibility_alignment | Unlabeled on holdout; entered contextual top-5 and displaced a labeled relevant (contributes to P@5 drop as non-relevant under eval rules). |
| relevant_left_contextual_top5 | enterprise_data_consulting | Clutch Technologies Inc. / Senior Data Engineer (`934daed08a238442`) | 3 | 90/78 | responsibility_alignment | Holdout-relevant (rel=3) was in legacy top-5 but not contextual top-5. |

## Unknown midpoint inflation

Among contextual top-5 rows: 101/101 (1.0000) show ≥1 unknown flag plus a soft midpoint component. Soft midpoints (≈0.55–0.72) plus unknown flags can keep weakly evidenced jobs competitive with stronger jd_resp rows.

## Slices (holdout)

### sparse_profiles
Personas: sparse_profile, emptyish_explorer — Few skills / missing seniority

| Arch | n | NDCG@10 | P@5 |
|---|---:|---:|---:|
| legacy | 2 | n/a | n/a |
| contextual | 2 | n/a | n/a |
| calibrated_blend | 2 | n/a | n/a |
| rrf | 2 | n/a | n/a |
| confidence_adaptive | 2 | n/a | n/a |
| union_rerank | 2 | n/a | n/a |
| evidence_penalty | 2 | n/a | n/a |
| unknown_cautious | 2 | n/a | n/a |

### rich_profiles
Personas: enterprise_data_consulting, audit_ontario_de_ai — experience_summary / capability_domains or dense skill+role stack

| Arch | n | NDCG@10 | P@5 |
|---|---:|---:|---:|
| legacy | 2 | 0.5314 | 0.7000 |
| contextual | 2 | 0.5620 | 0.5000 |
| calibrated_blend | 2 | 0.5026 | 0.5000 |
| rrf | 2 | 0.3012 | 0.4000 |
| confidence_adaptive | 2 | 0.4149 | 0.5000 |
| union_rerank | 2 | 0.5456 | 0.6000 |
| evidence_penalty | 2 | 0.5015 | 0.6000 |
| unknown_cautious | 2 | 0.5015 | 0.6000 |

### career_changers
Personas: career_changer — Only one holdout persona — slice is thin

| Arch | n | NDCG@10 | P@5 |
|---|---:|---:|---:|
| legacy | 1 | n/a | n/a |
| contextual | 1 | n/a | n/a |
| calibrated_blend | 1 | n/a | n/a |
| rrf | 1 | n/a | n/a |
| confidence_adaptive | 1 | n/a | n/a |
| union_rerank | 1 | n/a | n/a |
| evidence_penalty | 1 | n/a | n/a |
| unknown_cautious | 1 | n/a | n/a |

### conventional_engineering
Personas: junior_fullstack, senior_backend, senior_frontend, platform_engineer, staff_platform, junior_sre — SWE / platform / SRE conventional tracks

| Arch | n | NDCG@10 | P@5 |
|---|---:|---:|---:|
| legacy | 6 | 0.8942 | 0.3333 |
| contextual | 6 | 0.9857 | 0.3333 |
| calibrated_blend | 6 | 0.9304 | 0.3333 |
| rrf | 6 | 0.6566 | 0.3333 |
| confidence_adaptive | 6 | 0.9857 | 0.3333 |
| union_rerank | 6 | 0.9857 | 0.3333 |
| evidence_penalty | 6 | 0.5039 | 0.2667 |
| unknown_cautious | 6 | 0.4707 | 0.2667 |

### applied_ai_roles
Personas: applied_ai, solutions_architect, ml_platform — Applied AI / solutions / ML platform intent

| Arch | n | NDCG@10 | P@5 |
|---|---:|---:|---:|
| legacy | 3 | 0.6490 | 0.3000 |
| contextual | 3 | 0.7920 | 0.3000 |
| calibrated_blend | 3 | 0.8020 | 0.3000 |
| rrf | 3 | 0.4903 | 0.3000 |
| confidence_adaptive | 3 | 0.6559 | 0.3000 |
| union_rerank | 3 | 0.7920 | 0.3000 |
| evidence_penalty | 3 | 0.7949 | 0.3000 |
| unknown_cautious | 3 | 0.7980 | 0.3000 |

### forward_deployed_roles
Personas: forward_deployed, fde_public_sector — FDE-focused personas

| Arch | n | NDCG@10 | P@5 |
|---|---:|---:|---:|
| legacy | 2 | 0.8118 | 0.4000 |
| contextual | 2 | 0.8118 | 0.4000 |
| calibrated_blend | 2 | 0.8118 | 0.4000 |
| rrf | 2 | 0.9178 | 0.6000 |
| confidence_adaptive | 2 | 0.7947 | 0.4000 |
| union_rerank | 2 | 0.8118 | 0.4000 |
| evidence_penalty | 2 | 0.7947 | 0.4000 |
| unknown_cautious | 2 | 0.8277 | 0.4000 |

### data_engineering_roles
Personas: senior_data_engineer, analytics_engineer, specialized_databricks — DE / analytics / lakehouse

| Arch | n | NDCG@10 | P@5 |
|---|---:|---:|---:|
| legacy | 3 | 0.6134 | 0.5000 |
| contextual | 3 | 0.5620 | 0.4000 |
| calibrated_blend | 3 | 0.6098 | 0.4000 |
| rrf | 3 | 0.5317 | 0.2000 |
| confidence_adaptive | 3 | 0.6540 | 0.5000 |
| union_rerank | 3 | 0.6187 | 0.4000 |
| evidence_penalty | 3 | 0.4257 | 0.2000 |
| unknown_cautious | 3 | 0.4271 | 0.2000 |

## Uncertainty vs legacy (paired persona diffs, bootstrap 95% CI)

### contextual
- ΔNDCG@10: 0.0528 [-0.0104, 0.1168] (n=12)
- ΔP@5: -0.0458 [-0.1000, 0.0000] (n=12)
- NDCG wins: senior_data_engineer, applied_ai, research_ml, platform_engineer, geo_ontario_only, audit_ontario_de_ai, staff_platform, enterprise_data_consulting
- NDCG losses: solutions_architect, specialized_databricks
- P@5 wins: research_ml
- P@5 losses: specialized_databricks, audit_ontario_de_ai, enterprise_data_consulting

### calibrated_blend
- ΔNDCG@10: 0.0355 [-0.0089, 0.0975] (n=12)
- ΔP@5: -0.0458 [-0.1000, 0.0000] (n=12)
- NDCG wins: applied_ai, research_ml, platform_engineer, specialized_databricks, geo_ontario_only, enterprise_data_consulting
- NDCG losses: senior_data_engineer, solutions_architect, audit_ontario_de_ai
- P@5 wins: research_ml
- P@5 losses: specialized_databricks, audit_ontario_de_ai, enterprise_data_consulting

### rrf
- ΔNDCG@10: -0.1585 [-0.2436, -0.0633] (n=12)
- ΔP@5: -0.1125 [-0.2125, -0.0167] (n=12)
- NDCG wins: senior_data_engineer, forward_deployed
- NDCG losses: applied_ai, research_ml, solutions_architect, platform_engineer, specialized_databricks, geo_ontario_only, audit_ontario_de_ai, staff_platform, enterprise_data_consulting
- P@5 wins: forward_deployed
- P@5 losses: senior_data_engineer, research_ml, specialized_databricks, geo_ontario_only, audit_ontario_de_ai, enterprise_data_consulting

### confidence_adaptive
- ΔNDCG@10: 0.0175 [-0.0265, 0.0579] (n=12)
- ΔP@5: -0.0292 [-0.0792, 0.0083] (n=12)
- NDCG wins: applied_ai, research_ml, platform_engineer, specialized_databricks, geo_ontario_only, staff_platform
- NDCG losses: senior_data_engineer, forward_deployed, solutions_architect, audit_ontario_de_ai, enterprise_data_consulting
- P@5 wins: research_ml
- P@5 losses: audit_ontario_de_ai, enterprise_data_consulting

### union_rerank
- ΔNDCG@10: 0.0596 [0.0095, 0.1178] (n=12)
- ΔP@5: -0.0292 [-0.0833, 0.0083] (n=12)
- NDCG wins: senior_data_engineer, applied_ai, research_ml, platform_engineer, specialized_databricks, geo_ontario_only, staff_platform, enterprise_data_consulting
- NDCG losses: solutions_architect, audit_ontario_de_ai
- P@5 wins: research_ml
- P@5 losses: specialized_databricks, audit_ontario_de_ai

### evidence_penalty
- ΔNDCG@10: -0.1329 [-0.2641, -0.0091] (n=12)
- ΔP@5: -0.1125 [-0.2000, -0.0333] (n=12)
- NDCG wins: applied_ai, research_ml, audit_ontario_de_ai
- NDCG losses: junior_fullstack, senior_data_engineer, forward_deployed, solutions_architect, platform_engineer, specialized_databricks, geo_ontario_only, staff_platform, enterprise_data_consulting
- P@5 wins: research_ml
- P@5 losses: junior_fullstack, senior_data_engineer, specialized_databricks, geo_ontario_only, enterprise_data_consulting

### unknown_cautious
- ΔNDCG@10: -0.1396 [-0.2615, -0.0140] (n=12)
- ΔP@5: -0.1292 [-0.2167, -0.0500] (n=12)
- NDCG wins: applied_ai, research_ml, forward_deployed, audit_ontario_de_ai
- NDCG losses: junior_fullstack, senior_data_engineer, solutions_architect, platform_engineer, specialized_databricks, geo_ontario_only, staff_platform, enterprise_data_consulting
- P@5 wins: (none)
- P@5 losses: senior_data_engineer, research_ml, platform_engineer, specialized_databricks, geo_ontario_only, enterprise_data_consulting

## Dev macros (NOT ship gate)

| Architecture | NDCG@10 | P@5 |
|---|---:|---:|
| legacy | 0.7482 | 0.7667 |
| contextual | 0.6655 | 0.6542 |
| calibrated_blend | 0.6795 | 0.6542 |
| rrf | 0.6713 | 0.6542 |
| confidence_adaptive | 0.6866 | 0.7042 |
| union_rerank | 0.6826 | 0.6542 |
| evidence_penalty | 0.6655 | 0.6542 |
| unknown_cautious | 0.6606 | 0.6042 |

See `api/test/eval/dev/README.md` for construction.
