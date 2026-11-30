# Contextual matching (Phases 2–6)

## Compatibility

- **Default:** `match_profile` / `POST /api/v1/match` without `ranking_mode` uses the legacy deterministic ranker (Slice-1 geo/gaps/platform fixes included).
- **Opt-in:** `ranking_mode=contextual|fast|deep` enables the feature-flagged contextual ranker. Still deterministic; **no LLM**, no résumé persistence.
- **Response metadata:** every match response includes top-level `ranking_mode` and a stable `ranker_version` string (algorithm id per path — not a git SHA) so agents can verify which ranker ran.
- Website Find My Matches continues to use `site/match-engine.js` (legacy-equivalent client path). Contextual ranking is API/MCP-only until a deliberate frontend port.

## Phase 2 fields (optional)

`experience_summary`, `career_direction`, `capability_domains`, `exclusions`, `experience`, `projects`, `years_by_domain`, `responsibilities`, `hard_requirements`.

Omitted ⇒ unknown, not a lack. Request-scoped only.

## Phase 3 job intelligence

- Request-time: `deriveJobIntelligence` in the Worker from title/track/tags/excerpt (`include_intelligence=true` on `get_job`).
- Offline Python: `jobseek.intelligence.extract` with content-hash provenance.
- **Not** bundled into the Worker snapshot (already near size policy). Full ingest-time sidecar on R2 would need Michael’s approval.

## Phase 4 ontology

`api/data/capability_ontology.json` and `jobseek/data/defaults/capability_ontology.yaml` — weighted directional transfers, not identity.

## Phase 5–6 ranking

Initial weight hypothesis: responsibility 30%, demonstrated experience 25%, technical 15%, seniority 10%, career 10%, compensation 5%, arrangement 5%.

Responsibility scores use JD **role-section** themes / responsibility snippets (boilerplate and culture copy stripped). `jd_resp` citations must be real responsibility sentences — never `The Opportunity:` title lines or “Whether you're building LLM…” culture blurbs. Themes are not claimed from title alone without role-text cues.

Missing an extra preferred family is **not** a negative: mixed DE+Applied-AI personas no longer emit `de_without_applied_ai_jd`.

Direct confirmed skill overlaps against job technology tags score at full weight (4 overlaps → ~1.0). Required vs mentioned still gates ontology transfer evidence; unspecified required-tech is `required_tech_unspecified`, not a candidate miss.

Ontology transfers only surface as positive/transferable evidence when the job **requires or prefers** the target capability and edge weight ≥ 0.5 (so `rag→machine learning:0.25` never appears as positive evidence).

`contextual` = deterministic contextual ranker. **`fast` is an intentional scoring alias of `contextual`** (identical scores and order; response `ranking_mode` / per-match `ranking_mode` are `fast`, with `ranker_version=githired.match.contextual.fast.v1`). Prefer documenting `contextual` unless a client wants the `fast` label. `deep` = same base path with extra responsibility emphasis (can change order; still no per-request LLM / full-JD fetch in this increment). Explainable `score_breakdown`, `ranking_confidence` (not hire probability), apply URL retained. Responsibility evidence prefers complete `jd_resp` sentences; hard truncations are labeled `jd_resp_excerpt` (display-only).

**Default remains legacy** until eval ship-gate passes (see `docs/ranking-eval.md`).

## Hopper CAD/USD

Investigation on frozen dataset `16d8cffe62f809d4`:

- **AI Trust** (`Forward Deployed Engineer, AI Trust and Reliability`) has Canada-remote USD and a Montréal bilingual CAD twin with the same English stem and 250k–320k band → eligible for sibling CAD relabel.
- **Travel Intelligence** (`Forward Deployed AI Engineer, Travel Intelligence`) is a different English stem; its CAD postings must **not** evidence-relabel AI Trust.

`jobseek.compensation.sibling_currency.reconcile_sibling_currency` implements that rule (stem + band + CAD sibling). Wired into `build_api_snapshot` (applies on next dataset export). Does not invent CAD without evidence. Covered by `tests/jobseek/test_sibling_currency.py`.

## Security

Job descriptions are untrusted. No model-assisted path and no LLM API keys in this increment. Profiles are not stored.
