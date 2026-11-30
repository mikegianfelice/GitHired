---
name: get-started
description: Get started with GitHired Canadian tech job search via MCP. Use after installing the plugin or when the user asks how to search Canada-eligible engineering jobs.
---

# Get started with GitHired

## When to use

- First-time setup after installing the GitHired plugin
- User asks how to search Canadian tech jobs through GitHired

## Instructions

1. Prefer GitHired MCP tools: `search_jobs`, `get_job`, `match_profile`, `get_market_stats`.
2. Search with Canada-relevant filters (remote Canada, province, city). Never invent jobs.
3. Use employer-advertised annual base salaries only; never invent pay.
4. Never invent Canadian work eligibility for US-only or ambiguous postings.
5. Do not auto-apply or upload/store résumés. `match_profile` is ephemeral and deterministic.
6. **Ranking:** omit `ranking_mode` (or set `legacy`) for the production default. For **rich profiles** (experience summary, capability domains, structured experience/projects), you may **explicitly** set `ranking_mode=contextual` (or `fast`/`deep`). That is a recommended opt-in, not the server default, and not claimed to always beat legacy. **`fast` is a scoring alias of `contextual`** (identical scores/order; metadata says `fast`). Prefer `contextual` unless you want the `fast` label. `deep` may reorder by emphasizing responsibilities.
7. Read top-level `ranking_mode` and `ranker_version` from the match response to verify which algorithm ran. Prefer complete `jd_resp` sentences (or marked `jd_resp_excerpt`); flag `responsibilities_unverified`. Omitted fields mean unknown, not a lack. Do not treat every mentioned technology as required. Scores are relevance, not hire probability.
8. Cite original employer apply URLs from tool results.
9. Docs: https://githired.ca/agents · Privacy: https://githired.ca/privacy · Terms: https://githired.ca/terms · Support: https://github.com/mikegianfelice/GitHired/issues

## Example prompts

- Find five remote Senior Data Engineer jobs in Canada.
- Find Toronto software roles advertising at least CAD $150,000.
- Match Python, SQL, Databricks to Canadian data engineering roles (default legacy ranking).
- With a rich profile, match using ranking_mode=contextual and report ranking_mode + ranker_version.
- Show GitHired market stats for remote roles in Ontario.
