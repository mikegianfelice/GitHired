---
framework_version: 1.0.0
---

<!--
Contains code copied or adapted from ai-job-search
(https://github.com/ai-job-search-dev/ai-job-search),
Copyright (c) 2026 Mads Lorentzen and ai-job-search contributors.
Licensed under the MIT License. See THIRD_PARTY_NOTICES.md.
-->
# Agent Guidelines: AI Job Search

This workspace is structured to manage job search activities, scraper tools, CVs, cover letters, and interview preparation.

## Thin-Pointer Design (Single Source of Truth)

To prevent duplication and configuration drift across different AI agent frameworks (Claude Code, Google Antigravity, Codex, Cursor, Gemini CLI, etc.), this workspace uses a unified thin-pointer design. All agent runtimes should load the canonical specifications and candidate profiles from the files and directories below:

1. **Personal Candidate Profile:**
   - The candidate profile, contact details, education, and target preferences are defined in [CLAUDE.md](CLAUDE.md) and the individual profile methodology files under [.claude/skills/job-application-assistant/](.claude/skills/job-application-assistant/) (specifically `01-*.md` etc.).
2. **Canonical Workflow Specifications:**
   - The step-by-step instructions and triggers for tasks (setup, scrape, rank, apply, upskill, interview) are defined in the [.claude/](.claude/) directory (specifically under `.claude/skills/` and `.claude/commands/`).
   - Do not duplicate these rules or specifications. Treat `.claude/` files as the single source of truth.
3. **Portal Search Skills:**
   - Job-portal search CLIs live under [.agents/skills/](.agents/skills/) in the portable Agent Skills format (with a `SKILL.md` per portal). Codex and Antigravity discover these automatically; the `/scrape` workflow in [.claude/skills/job-scraper/](.claude/skills/job-scraper/) orchestrates them.
4. **Headless discovery (`githired` / `jobseek`):**
   - Canada-remote ATS discovery, hard filters, deterministic (+ optional LLM) ranking, and digests live in the [`jobseek/`](jobseek/) package (`githired setup|discover|rank|jobs|digest|sources|doctor`). Config under [`config/`](config/). Docs: [`docs/discovery.md`](docs/discovery.md). SQLite is the authoritative store.
5. **Cursor:**
   - Thin pointers only in [`.cursor/rules/`](.cursor/rules/) and [`.cursor/skills/`](.cursor/skills/) — they Read `.claude/` specs and invoke `githired`; do not duplicate command bodies.
6. **Public match_profile ranking (API/MCP):**
   - **Server default remains `ranking_mode=legacy`** (omit the field or set `legacy`). Do not treat contextual as the production default.
   - For **rich candidate profiles** (experience summary, capability domains, structured experience/projects, responsibilities), agents may **explicitly opt in** with `ranking_mode=contextual` (or `fast` / `deep`). This is a recommended opt-in for richer context — not a claim that contextual always beats legacy, and not a passed ship gate.
   - **`fast` is an intentional scoring alias of `contextual`**: same match scores and order; top-level and per-match `ranking_mode` report `fast`, and `ranker_version` is `githired.match.contextual.fast.v1`. Prefer `contextual` unless a client specifically wants the `fast` label. `deep` reweights toward responsibilities and can change order.
   - Responses include top-level `ranking_mode` and a stable `ranker_version` string so clients can verify which algorithm ran.
   - Accuracy rules: omitted fields mean **unknown**, not a lack; scores are **relevance**, not hire probability; prefer `jd_resp` (complete sentences) or clearly marked `jd_resp_excerpt` evidence and flag `responsibilities_unverified`; do not treat every mentioned tech as required; never invent salaries or Canadian eligibility. Profiles are not persisted. See [docs/contextual-matching.md](docs/contextual-matching.md) and [docs/ranking-eval.md](docs/ranking-eval.md).
