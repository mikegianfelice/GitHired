# Development ranking set (NOT the ship-gate holdout)

## Purpose

Hyperparameter checks for eval-only fusion architectures (`api/test/eval/architectures.mjs`).  
**Ship gate and holdout labels are untouched** (`eval_snapshot_16d8cffe62f809d4`, `eval_labels.json`, `baseline_report.json`).

## How it was built

1. Took live Worker snapshot jobs whose ids are **not** in the holdout 84-job fixture.
2. Selected 22 roles spanning DE, FDE, applied-AI/IC, platform, SWE, classical ML, data-platform SWE.
3. Wrote synthetic personas (no real PII) in `dev_personas.json`.
4. Labeled persona↔job relevance in `dev_labels.json` by reading each job’s `description_excerpt`, title, technologies, seniority, and geo/arrangement — same criteria as holdout. Labels are **not** produced by asking an LLM to judge the ranker.

## Files

| File | Role |
|------|------|
| `dev_snapshot.json` | Frozen-at-build subset of non-holdout jobs |
| `dev_personas.json` | 4 development personas |
| `dev_labels.json` | Human-justified relevance labels |

## Usage

```bash
cd api
node test/eval/run_architecture_study.mjs
```

Dev metrics in the report are labeled **dev**. Holdout metrics are labeled **holdout**. Only holdout can inform the ship gate (and this study still does **not** change the production default).
