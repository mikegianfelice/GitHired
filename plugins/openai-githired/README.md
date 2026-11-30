# GitHired — ChatGPT / Codex plugin (source)

Portable Agent Plugins package for the shared ChatGPT + Codex directory.

**Version:** `1.0.3` (see `plugin.json`)  
**Prior built ZIP:** `releases/chatgpt-plugin-githired-1.0.2/githired-chatgpt-plugin-1.0.2.zip`  
**Not submitted** until the owner uploads a new package in the OpenAI Plugins portal (this repo alone does not publish).

## Layout

```
openai-githired/
├── plugin.json          # Agent Plugins + extensions.com.openai (v1.0.3)
├── mcp.json             # remote streamable-http → api.githired.ca/mcp
├── assets/              # logo + composer icons (light/dark PNG)
└── skills/get-started/SKILL.md
```

## match_profile notes (for listing / skills)

- **Default:** omit `ranking_mode` or set `legacy`.
- **Recommended explicit opt-in for rich profiles:** `ranking_mode=contextual|fast|deep`.
- **`fast` ≡ `contextual` scoring** (identical scores/order; metadata reports `fast`). Prefer `contextual` unless you want the `fast` label.
- Responses include `ranking_mode` and stable `ranker_version`.
- Optional Phase 2 fields (`experience_summary`, `capability_domains`, `experience`, `projects`, …) — omitted means unknown.
- Scores are relevance, not hire probability. Never invent salaries or Canadian eligibility. Profiles are not stored.

## Listing URLs (live)

| Field | URL |
| --- | --- |
| Website | https://githired.ca |
| Agents / MCP | https://githired.ca/agents |
| Privacy | https://githired.ca/privacy |
| Terms | https://githired.ca/terms |
| Support | https://github.com/mikegianfelice/GitHired/issues |
| Live MCP | https://api.githired.ca/mcp |

## Registration status (from repo docs)

In-repo package only until owner submission. See `docs/mcp-distribution-report.md` and `releases/chatgpt-plugin-githired-1.0.2/OWNER_SUBMISSION_STEPS.md`. Live ChatGPT usage today is most likely a **custom MCP** connection to `https://api.githired.ca/mcp` (agents page documents that path); whether a directory/plugin package was ever published cannot be confirmed from this repo alone.

## Missing for final “Submit for review”

- Demo recording HTTPS URL (`review.demo_recording_url`)
- OpenAI identity verification + policy attestations (dashboard)
- Optional: dedicated support email (Issues used today)
- Rebuild ZIP from this `1.0.3` source before any new portal upload
