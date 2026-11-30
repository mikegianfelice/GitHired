# Ranking evaluation suite (Phase 7)

Reproducible offline eval for GitHired `match_profile` ranking.

## Fixtures (holdout — do not retune)

| File | Purpose |
|------|---------|
| `api/test/fixtures/eval_snapshot_16d8cffe62f809d4.json` | Frozen compact subset (84 jobs) of dataset `16d8cffe62f809d4` |
| `api/test/fixtures/eval_personas.json` | ≥20 varied synthetic personas (no real PII) |
| `api/test/fixtures/eval_labels.json` | Human-reviewed relevance labels + pairwise prefs + hard negatives + explanation checks |

Labels are checked against `description_excerpt` (role section when present), title, technologies, and geo — **not** title/track alone. They are **not** produced by asking an LLM to judge the same LLM ranker.

**Committed source of truth for holdout macros:** `api/test/eval/baseline_report.json`.

## Run

```bash
cd api
node test/eval/run_eval.mjs --mode=both
# writes api/test/eval/out/eval_report.json (gitignored)

node test/eval/run_architecture_study.mjs
# writes api/test/eval/out/architecture_study.{json,md} and committed copies under api/test/eval/studies/

node test/eval/chatgpt_cases/run_suite.mjs
# Separate ChatGPT-case regression suite (NOT holdout). Writes api/test/eval/studies/chatgpt_case_regression.{json,md}
```

### ChatGPT-case suite (separate from holdout and from `dev/`)

Path: `api/test/eval/chatgpt_cases/`. Named jobs from the post-MCP-refresh investigation (Procurify EM, Wrapbook, Tempo, numbered seniority, etc.). Labels justified from JD text + stated IC/~5y/senior/applied-AI intent. Eval-only prototypes live in `prototypes.mjs`. **Do not** retune holdout labels or enable a new production default from this suite.

## Metrics

NDCG@10, P@5, P@10, Recall@50, pairwise, eligibility/dup/claim rates, explanation-accuracy (contextual; includes `jd_resp` content checks), local CPU latency.

### Holdout baseline (committed `baseline_report.json`)

| Mode | NDCG@10 | P@5 | P@10 | Recall@50 | Pairwise | Explain | p50/p95 ms |
|------|---------|-----|------|-----------|----------|---------|------------|
| legacy (default) | 0.7339 | 0.4792 | 0.3733 | 0.9792 | 0.8750 | n/a | ~1.2 / ~3.4 |
| contextual (flag) | 0.7867 | 0.4333 | 0.3664 | 1.0000 | 0.8333 | 1.0000 | ~8.9 / ~15.2 |

**Ship gate: FAIL** — a new default is allowed only if it wins NDCG@10 **and** does not lose P@5 vs legacy on this frozen holdout. Contextual wins NDCG@10 but loses P@5. **Flag stays off; production default remains legacy.**

Do not change the gate threshold, retune holdout labels, drop hard negatives, or edit the frozen snapshot to flatter any ranker.

#### Key personas (from committed baseline)

| Persona | Legacy NDCG@10 / P@5 | Contextual NDCG@10 / P@5 |
|---------|----------------------|---------------------------|
| audit_ontario_de_ai | 0.658 / 1.00 | 0.684 / 0.80 |
| research_ml | 0.880 / 0.75 | 0.948 / 0.80 |
| applied_ai | 0.439 / 0.40 | 0.738 / 0.40 |
| forward_deployed | 0.812 / 0.40 | 0.812 / 0.40 |
| senior_data_engineer | 0.714 / 0.60 | 0.813 / 0.60 |

## Architecture study (eval-only)

Fusion / penalty variants live in `api/test/eval/architectures.mjs` and are **not** production ranking modes (no new live `ranking_mode` enum values). See:

- `api/test/eval/studies/architecture_study.md`
- `api/test/eval/studies/architecture_study.json`
- Dev set (non-holdout): `api/test/eval/dev/`

As of that study, **no architecture passes the unchanged ship gate** on holdout. Closest NDCG gains still lose P@5 vs legacy.

## Feature flag / agent guidance

- Production default remains `ranking_mode=legacy` (omit the field).
- For rich candidate profiles, agents may **explicitly opt in** to `ranking_mode=contextual|fast|deep` — recommended opt-in, not default, not a passed ship gate, not always better than legacy.
- Responses include `ranking_mode` and a stable `ranker_version`.
