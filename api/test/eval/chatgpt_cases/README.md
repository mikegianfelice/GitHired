# ChatGPT-case regression suite (NOT holdout)

## Purpose

Separate development regression suite for issues observed after a ChatGPT MCP
`match_profile` run on dataset `16d8cffe62f809d4` (management vs IC, seniority
levels, confidence/unknown calibration, technical saturation, demonstrated
experience midpoints, Tempo research_ml title classification, jd_resp truncation,
fast≡contextual metadata).

**Not** the ship-gate holdout. Do **not** edit:

- `api/test/fixtures/eval_snapshot_16d8cffe62f809d4.json`
- `api/test/fixtures/eval_personas.json`
- `api/test/fixtures/eval_labels.json`
- `api/test/eval/baseline_report.json`

The earlier 4-persona set under `api/test/eval/dev/` stays as-is.

## Reproduction honesty

We could **not** reconstruct Michael’s exact ChatGPT tool arguments. Closest
local fingerprint for Procurify `responsibility≈0.94`, `technical=1.0`,
`confidence=0.60`, `responsibilities_unverified` is:

- omit `seniority`, **and/or**
- include `Engineering Manager` in `preferred_roles`

with a rich skill/role stack on the live snapshot. That fires title affinity
without `peopleMgrVsIc` (which requires `seniority ∈ {mid,senior,staff,principal}`
and no manager token in preferred roles).

Primary labeled persona `stated_ic_applied_ai_senior_5y` encodes **stated intent**
(hands-on IC, ~5y, seeking senior, applied AI + DE, not people management) — not
a claim that it equals the ChatGPT payload.

## Labels

Human-justified from job title + `description_excerpt` + stated intent.
No LLM-as-judge. No invented CAD or eligibility claims.

## Usage

```bash
cd api
node test/eval/chatgpt_cases/run_suite.mjs
```

Reports write to `api/test/eval/studies/chatgpt_case_regression.{json,md}`.
Holdout macros are printed as a **non-tuning check only**.

## Metrics note

On this 20-job labeled pool with the IC persona (`seniority=senior`), production
contextual already demotes Procurify via `peopleMgrVsIc`, so P@5/NDCG@10 sit near
the ceiling. Treat suite macros as regression guards + named-rank diagnostics, not
as a ship-gate substitute. Eval-only prototypes that reshuffle a saturated top-k
can lower NDCG@10 without “fixing” the ChatGPT failure modes; the holdout check
is the honesty check that those prototypes are not production-ready.
