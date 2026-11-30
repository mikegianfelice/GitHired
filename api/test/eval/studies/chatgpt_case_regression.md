# ChatGPT-case regression report

Generated: 2026-11-30T12:39:36.050Z
Suite jobs N=20; primary persona `stated_ic_applied_ai_senior_5y`.

## Reproduction

- Exact ChatGPT args reconstructed: **false**
- Could not reconstruct exact ChatGPT MCP arguments. Primary persona encodes stated intent only. Diagnostic persona approximates Procurify fingerprint (omit seniority + Engineering Manager in preferred_roles).
- Procurify diagnostic fingerprint: rank=1 resp=0.94 tech=1 conf=0.6 unk=["responsibilities_unverified","experience_requirement_unknown","required_tech_unspecified"]
- fast≡contextual scores/order on suite: **true**; result-level modes on fast: ["fast"]

## Suite metrics (labeled persona)

| Method | Metrics |
|--------|---------|
| legacy | P@5=1.0000 NDCG@10=0.9301 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=0.8000 R@50=0.9000 |
| contextual | P@5=1.0000 NDCG@10=1.0000 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=1.0000 R@50=1.0000 |
| fast | P@5=1.0000 NDCG@10=1.0000 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=1.0000 R@50=1.0000 |
| deep | P@5=1.0000 NDCG@10=1.0000 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=1.0000 R@50=1.0000 |
| eval_proto_mgmt_ic | P@5=1.0000 NDCG@10=1.0000 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=1.0000 R@50=1.0000 |
| eval_proto_seniority_levels | P@5=1.0000 NDCG@10=0.9488 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=0.9000 R@50=1.0000 |
| eval_proto_confidence_tech | P@5=1.0000 NDCG@10=0.9622 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=0.9000 R@50=1.0000 |
| eval_proto_demonstrated | P@5=1.0000 NDCG@10=0.9488 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=0.9000 R@50=1.0000 |
| eval_proto_applied_ai_rescue | P@5=1.0000 NDCG@10=0.9488 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=0.9000 R@50=1.0000 |
| eval_proto_combined | P@5=1.0000 NDCG@10=0.9622 NDCG@5=1.0000 P@1=1.0000 P@3=1.0000 P@10=0.9000 R@50=1.0000 |

## Latency (suite snapshot)

- legacy: 18.9 ms
- contextual: 30.53 ms
- fast: 7.81 ms
- deep: 6.5 ms

## Holdout check (non-tuning)

Non-tuning check only. Holdout was not used to choose the method. Ship gate unchanged.
- contextual: P@5=0.4333 NDCG@10=0.7867
- eval_proto_combined: P@5=0.3833 NDCG@10=0.7410

Ship gate unchanged: contextual becomes default only if NDCG@10↑ and P@5 not↓ vs legacy on frozen holdout.

