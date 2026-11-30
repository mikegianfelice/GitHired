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

Modes: `legacy` (production default), `contextual`, `deep`, or `both`.

## Metrics

NDCG@10, P@5, P@10, Recall@50, pairwise accuracy, eligibility violation rate, duplicate rate, unsupported qualification-claim rate, hire-probability claim rate (affirmative only), explanation-accuracy checks (contextual), local CPU p50/p95 latency.

Committed macro snapshot: `api/test/eval/baseline_report.json`.

### Baseline (recomputed after JD-theme responsibility fix)

Frozen dataset `16d8cffe62f809d4`, 22 personas / 84 jobs.

| Mode | NDCG@10 | P@5 | P@10 | Recall@50 | Pairwise | Explain acc | p50 / p95 ms |
|------|---------|-----|------|-----------|----------|-------------|--------------|
| legacy (default) | 0.7339 | 0.4792 | 0.3733 | 0.9792 | 0.8750 | n/a | ~1.2 / ~3.0 |
| contextual (flag) | 0.6776 | 0.4333 | 0.3025 | 1.0000 | 1.0000 | 1.0000 | ~6.4 / ~10.2 |

**Ship gate (not met):** contextual must win NDCG@10 **and** not lose P@5 before any default flip. Contextual stays flag-off.

#### Key personas (contextual vs legacy)

| Persona | Legacy NDCG@10 / P@5 | Contextual NDCG@10 / P@5 | Notes |
|---------|----------------------|---------------------------|-------|
| audit_ontario_de_ai | 0.658 / 1.00 | 0.744 / 0.80 | Wrapbook #1 contextual; pairwise 1.0; explain checks pass |
| research_ml | 0.880 / 0.75 | 0.948 / 0.80 | Affirm MLE tops contextual |
| applied_ai | 0.439 / 0.40 | 0.591 / 0.40 | Improves NDCG; P@5 flat |
| forward_deployed | 0.812 / 0.40 | 0.385 / 0.20 | Still weak — more FDE labels/JD cues needed |
| senior_data_engineer | 0.714 / 0.60 | 0.740 / 0.80 | Modest win |

## Feature flag

Production default remains `ranking_mode=legacy` (omit the field). Contextual/deep are explicit opt-in on MCP/REST.
