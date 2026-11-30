# Ranking evaluation suite (Phase 7)

Reproducible offline eval for GitHired `match_profile` ranking.

## Fixtures

| File | Purpose |
|------|---------|
| `api/test/fixtures/eval_snapshot_16d8cffe62f809d4.json` | Frozen compact subset (84 jobs) of dataset `16d8cffe62f809d4` |
| `api/test/fixtures/eval_personas.json` | ≥20 varied synthetic personas (no real PII) |
| `api/test/fixtures/eval_labels.json` | Human-reviewed relevance labels + pairwise prefs + hard negatives + explanation checks |

Labels are checked against `description_excerpt` (role section when present), title, technologies, and geo — **not** title/track alone. They are **not** produced by asking an LLM to judge the same LLM ranker.

## Run

```bash
cd api
node test/eval/run_eval.mjs --mode=both
# writes api/test/eval/out/eval_report.json
```

## Metrics

NDCG@10, P@5, P@10, Recall@50, pairwise, eligibility/dup/claim rates, explanation-accuracy (contextual; includes `jd_resp` content checks), local CPU latency.

Committed snapshot: `api/test/eval/baseline_report.json`.

### Baseline (JD-theme + technical-signal fix)

| Mode | NDCG@10 | P@5 | P@10 | Recall@50 | Pairwise | Explain | p50/p95 ms |
|------|---------|-----|------|-----------|----------|---------|------------|
| legacy (default) | 0.7339 | 0.4792 | 0.3733 | 0.9792 | 0.8750 | n/a | ~1.0 / ~2.9 |
| contextual (flag) | 0.6486 | 0.4167 | 0.3321 | 1.0000 | 0.8333 | 1.0000 | ~7.8 / ~12.2 |

**Ship gate: FAIL** — contextual must win NDCG@10 and not lose P@5. Flag stays off.

#### Why macro still trails legacy

1. Fixed this increment: technical scores no longer collapse confirmed tag overlaps to ~0.26–0.35; culture boilerplate no longer grants `applied_ai` / `forward_deployed`.
2. Remaining gap: contextual promotes applied-adjacent roles that are unlabeled or weakly labeled on the frozen set, while legacy’s title-heavy DE stack overlaps the labeled relevant set more. Labels are not retuned to flatter the ranker.

#### Key personas

| Persona | Legacy NDCG@10 / P@5 | Contextual NDCG@10 / P@5 |
|---------|----------------------|---------------------------|
| audit_ontario_de_ai | 0.658 / 1.00 | 0.684 / 0.80 |
| research_ml | 0.880 / 0.75 | 0.948 / 0.80 |
| applied_ai | 0.439 / 0.40 | 0.591 / 0.40 |
| forward_deployed | 0.812 / 0.40 | 0.436 / 0.20 |
| senior_data_engineer | 0.714 / 0.60 | 0.813 / 0.60 |

## Feature flag

Production default remains `ranking_mode=legacy`. Opt in with `ranking_mode=contextual|fast|deep`.
