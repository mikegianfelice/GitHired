# Ranking evaluation suite (Phase 7)

Reproducible offline eval for GitHired `match_profile` ranking.

## Fixtures

| File | Purpose |
|------|---------|
| `api/test/fixtures/eval_snapshot_16d8cffe62f809d4.json` | Frozen compact subset (84 jobs) of dataset `16d8cffe62f809d4` |
| `api/test/fixtures/eval_personas.json` | ≥20 varied synthetic personas (no real PII) |
| `api/test/fixtures/eval_labels.json` | Manually curated relevance labels + pairwise prefs + hard negatives |

Labels use title/track/geo/responsibility orientation criteria from the matching audit. They are **not** produced by asking an LLM to judge the same LLM ranker.

## Run

```bash
cd api
node test/eval/run_eval.mjs --mode=both
# writes api/test/eval/out/eval_report.json
```

Modes: `legacy` (production default), `contextual`, `deep`, or `both`.

## Metrics

NDCG@10, P@5, P@10, Recall@50, pairwise accuracy, eligibility violation rate, duplicate rate, unsupported qualification-claim rate, hire-probability claim rate (affirmative only; disclaimers excluded), local CPU p50/p95 latency.

Committed macro snapshot: `api/test/eval/baseline_report.json` (recomputed via the command above).

### Baseline (computed 2026-11-30, frozen dataset `16d8cffe62f809d4`, 22 personas / 84 jobs)

| Mode | NDCG@10 | P@5 | P@10 | Recall@50 | Pairwise | Elig viol | Dup | Unsupported claims | Hire-prob claims | p50 ms | p95 ms |
|------|---------|-----|------|-----------|----------|-----------|-----|--------------------|------------------|--------|--------|
| legacy (default) | 0.7376 | 0.4792 | 0.3567 | 0.9792 | 1.0000 | 0 | 0 | 0 | 0 | 1.13 | 3.19 |
| contextual (flag) | 0.7580 | 0.4458 | 0.3567 | 0.9792 | 1.0000 | 0 | 0 | 0 | 0 | 5.30 | 8.85 |

Latency is local CPU wall time of `matchProfileWithMode` over the frozen snapshot, not Worker network latency. Contextual is **not** the production default; a measured NDCG@10 edge alone is not treated as a ship gate to flip the default.

## Feature flag

Production default remains `ranking_mode=legacy` (omit the field). Contextual/deep are explicit opt-in on MCP/REST.
