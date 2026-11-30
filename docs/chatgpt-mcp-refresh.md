# ChatGPT ↔ GitHired MCP: refresh & republication

**Status from this repository:** the in-repo package `plugins/openai-githired/` (now **1.0.3**) is prepared for OpenAI directory/plugin submission but **has not been submitted** from this automation (see `docs/mcp-distribution-report.md`: “Actual submissions completed: None”). Live agent docs at https://githired.ca/agents instruct users to add a **custom MCP** at `https://api.githired.ca/mcp`. We **cannot know from here** whether Michael’s ChatGPT workspace uses (a) a personal/custom MCP connection, (b) a workspace-published app, or (c) a directory-submitted plugin — those live only in his OpenAI account.

**Do not invent or claim a registration.** Below are the procedures for each real path, with OpenAI documentation sources. This agent does **not** submit to OpenAI or use any portal write.

## Path A — Custom MCP plugin connected in ChatGPT

Typical for “paste `https://api.githired.ca/mcp`” installs (matches https://githired.ca/agents).

1. Deploy API Worker so live `tools/list` / tool descriptions match production (already how GitHired ships).
2. In ChatGPT (web): open **Plugins** → open the GitHired / custom MCP connection → **Refresh** (pulls tool names, descriptions, schemas, annotations from the live MCP).
3. Confirm advertised metadata changed (e.g. `match_profile` description mentioning `ranking_mode` / `ranker_version`).
4. Start a **new** conversation and re-test.

Sources:

- [Connect and test your plugin — Refresh metadata](https://developers.openai.com/plugins/deploy/connect-chatgpt)
- [Add custom MCP server](https://developers.openai.com/api/docs/guides/custom-mcp-server) (manage/refresh tools from app details)

**Note:** UI labels move; community reports that Refresh may sit under connection details / Actions rather than a top-level Connectors path ([community thread](https://community.openai.com/t/incorrect-ui-path-in-apps-sdk-docs-connect-chatgpt-refreshing-metadata/1372893)).

## Path B — Workspace-published app (Business / Enterprise / Edu)

1. Admin opens workspace app settings for the published GitHired app.
2. Under Actions / app details, use **Refresh** where available to re-scan the MCP origin (Enterprise/Edu may have more controls than Business).
3. If Business plan docs say apps cannot be updated after publish at launch, the workaround is recreate/republish the app (see Help: [Developer mode and MCP apps in ChatGPT](https://help.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt-beta) as cited in community discussion).
4. After refresh/republish, start a new conversation.

Sources: same Connect/Refresh docs as Path A; Business vs Enterprise behavior is plan-dependent and should be verified in the current OpenAI admin UI.

## Path C — Directory / submitted plugin package (`plugins/openai-githired/`)

1. Bump package version (done in-repo to **1.0.3**), update skills/release notes, rebuild ZIP from `plugins/openai-githired/`.
2. Owner: OpenAI identity verification + policy attestations in the plugin submission portal.
3. Upload new draft version → connect MCP origin `https://api.githired.ca/mcp` → domain verification → scan tools → demo recording → submit for review.
4. After approval, **publish** the new version (replaces previous).
5. **Continuous review:** after publication, OpenAI periodically re-fetches live MCP tools; tool schema/description updates can propagate without a new plugin version once checks pass. Changes to **submitted plugin information or imported skills** still require a **new draft version, review, and publication**. MCP origin host cannot change between versions.

Sources:

- [Remote MCP server review requirements — Ongoing maintenance](https://developers.openai.com/plugins/deploy/app-review)
- [Connect and test your plugin](https://developers.openai.com/plugins/deploy/connect-chatgpt) (published plugins use continuous review for tool updates)

## What this increment did **not** do

- No OpenAI portal upload, submit, or account write.
- No new `ranking_mode` enum values on the live MCP `inputSchema` (ChatGPT freezes `tools/list`).
- Production default remains **legacy**.
