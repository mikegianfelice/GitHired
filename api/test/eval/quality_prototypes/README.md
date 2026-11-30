# Quality prototypes (eval-only)

Probes for contextual ranker gaps: junior/seniority separation, `capability_domains`,
negative `career_direction`, and score saturation.

**Does not change production scoring.** Legacy remains the default. Ship gate unchanged.

## Run

```bash
cd api
node test/eval/quality_prototypes/run_quality_study.mjs
```

Writes `api/test/eval/studies/quality_prototype_study.{json,md}`.

## Holdout

Measured **once** at the end of the study as a frozen check. Hyperparameters were
chosen before that measurement (see `QUALITY_HYPERPARAMS` in `prototypes.mjs`).
Do not retune holdout labels.
