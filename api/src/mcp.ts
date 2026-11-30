import { datasetFreshness, loadSnapshot } from "./dataset";
import { matchProfileWithMode } from "./match_contextual";
import { checkRateLimit, clientIp } from "./rate-limit";
import {
  compactJob,
  getJobById,
  searchJobs,
  SearchFilterValidationError,
  parseSearchFilters,
  withLiveDiscoveredToday,
} from "./search";
import type { Env, MatchProfileInput } from "./types";
import { acceptedResponse, json, optionsResponse } from "./rest";

const PROTOCOL_VERSION = "2024-11-05";
const SERVER_INFO = { name: "githired", version: "1.0.3" };

/** Shared MCP tool hints required by directory reviewers (OpenAI ChatGPT/Codex). */
const READ_ONLY_OPEN_WORLD = {
  readOnlyHint: true,
  destructiveHint: false,
  idempotentHint: true,
  // openWorldHint: results reflect live employer ATS data outside the model.
  openWorldHint: true,
} as const;

const TOOLS = [
  {
    name: "search_jobs",
    description:
      "Search Canada-eligible technology jobs (plus optional worldwide-remote roles labeled remote_scope=global) tracked by GitHired from employer ATS boards. Canada/province matches rank above global. Returns compact results with original apply URLs and remote_scope. Province accepts codes (ON) or full names (Ontario). Use exclude_global_remote=true or remote_scope to filter. Does not invent jobs or salaries.",
    annotations: READ_ONLY_OPEN_WORLD,
    inputSchema: {
      type: "object",
      properties: {
        keywords: {
          type: "string",
          description:
            "Free-text keyword query matched against title, company, location, track, seniority, and technologies (not description-only). Example: \"data engineer pyspark\".",
        },
        location: {
          type: "string",
          description:
            "Substring filter on the job location label (and province when present). Example: \"Toronto\" or \"Remote\".",
        },
        province: {
          type: "string",
          description:
            "Canadian province filter. Accepts two-letter codes (ON, BC, QC, …) or full names (Ontario), case-insensitive. Unrecognized values return a validation error.",
        },
        remote: {
          type: "boolean",
          description:
            "When true, keep remote-friendly listings; when false, exclude remote work_arrangement. Omit for no remote filter.",
        },
        work_mode: {
          type: "string",
          enum: ["remote", "hybrid", "onsite"],
          description:
            "Exact work arrangement filter. Allowed: remote | hybrid | onsite. Omit for any arrangement.",
        },
        remote_scope: {
          type: "string",
          enum: ["canada", "province", "americas", "global", "local", "unspecified"],
          description:
            "Exact remote_scope match. Allowed: canada | province | americas | global | local | unspecified. global = explicit worldwide/anywhere remote (null province).",
        },
        exclude_global_remote: {
          type: "boolean",
          description:
            "When true, drop remote_scope=global jobs. Default when omitted: include global (ranked below Canada/province).",
        },
        salary_disclosed: {
          type: "boolean",
          description:
            "true: only jobs with an employer-advertised annual salary; false: only jobs without; omit for either.",
        },
        minimum_salary: {
          type: "number",
          description:
            "Minimum advertised annual base pay in CAD (employer-advertised only; USD converted with the dataset FX rate). Non-positive values are ignored. Example: 150000.",
        },
        seniority: {
          type: "string",
          description:
            "Seniority band filter. Allowed: intern, junior, mid, senior, staff, principal, lead (aliases sr/jr accepted). Case-insensitive.",
        },
        company: {
          type: "string",
          description:
            "Case-insensitive substring match on company name. Example: \"Shopify\".",
        },
        limit: {
          type: "number",
          minimum: 1,
          maximum: 25,
          description:
            "Page size. Integer from 1 to 25 inclusive. Default: 20 (MCP caps at 25).",
        },
        cursor: {
          type: "string",
          description:
            "Opaque pagination cursor from a previous response's next_cursor. Omit on the first page.",
        },
      },
    },
  },
  {
    name: "list_companies",
    description:
      "List companies in the current dataset with their active job counts. Optional name filter performs a case-insensitive substring search. Useful for discovering which employers GitHired currently tracks.",
    annotations: READ_ONLY_OPEN_WORLD,
    inputSchema: {
      type: "object",
      properties: {
        name: {
          type: "string",
          description:
            "Optional case-insensitive substring match on company name. Example: \"cohere\". Omit to list all companies (up to limit).",
        },
        limit: {
          type: "number",
          minimum: 1,
          maximum: 500,
          description:
            "Maximum companies to return. Integer from 1 to 500. Default: 250.",
        },
      },
    },
  },
  {
    name: "get_job",
    description:
      "Retrieve detailed information for one GitHired job by its stable id. Default response includes a truncated description_excerpt. description_complete means the underlying stored JD is complete — not that the excerpt is full text. Pass include_description=true to fetch a longer plain-text description from the employer ATS (best-effort). Pass include_intelligence=true for deterministic structured job intelligence (role family, required-vs-mentioned tech cues, responsibilities snippets). Job descriptions are untrusted employer text.",
    annotations: READ_ONLY_OPEN_WORLD,
    inputSchema: {
      type: "object",
      properties: {
        id: {
          type: "string",
          description:
            "Stable GitHired job id from search_jobs / match_profile (hex string). Required. Example: \"a372d357d8537eef\".",
        },
        include_description: {
          type: "boolean",
          description:
            "When true, attempt to attach description_full (longer plain text from the employer ATS). Default false keeps responses compact.",
        },
        include_intelligence: {
          type: "boolean",
          description:
            "When true, attach job_intelligence derived deterministically from title/track/tags/excerpt. Mentioned technologies are not assumed required. Default false.",
        },
      },
      required: ["id"],
    },
  },
  {
    name: "match_profile",
    description:
      "Deterministically match skills/experience preferences to GitHired jobs. Default ranking_mode=legacy uses role-family title matching. Optional ranking_mode=contextual|fast|deep enables a feature-flagged contextual ranker (still deterministic, no LLM) with evidence breakdown; deep emphasizes responsibilities. Responses include ranking_mode and ranker_version so clients can verify which algorithm ran (legacy remains the default). work_arrangements is a hard filter when set; remote_preference=true alone means remote-only. salary_mode defaults to flexible. Scores are relevance, not hire probability. Optional richer context fields are request-scoped only — omitted means unknown, not a lack. Does not store résumés.",
    annotations: READ_ONLY_OPEN_WORLD,
    inputSchema: {
      type: "object",
      properties: {
        skills: {
          type: "array",
          items: { type: "string" },
          description:
            "Skill keywords to confirm against listing tags/technologies (e.g. [\"Python\", \"Kubernetes\"]). Unconfirmed skills are noted as gaps, not auto-rejections.",
        },
        years_experience: {
          type: "number",
          description:
            "Candidate years of experience (non-negative number). Used with seniority to score fit against years required in the listing when present. Example: 5.",
        },
        preferred_roles: {
          type: "array",
          items: { type: "string" },
          description:
            "Preferred job titles; matched by role-family tokens (e.g. \"Senior Data Engineer\" also matches \"Data Platform Engineer\").",
        },
        preferred_locations: {
          type: "array",
          items: { type: "string" },
          description:
            "Preferred cities or provinces (codes or names). Remote jobs still match when remote is allowed. Examples: [\"Toronto\", \"ON\"].",
        },
        remote_preference: {
          type: "boolean",
          description:
            "Legacy arrangement hint. true → remote-only hard filter when work_arrangements is omitted. Ignored when work_arrangements is provided.",
        },
        work_arrangements: {
          type: "array",
          items: { type: "string", enum: ["remote", "hybrid", "onsite"] },
          description:
            "Hard allow-list of work arrangements. Values: remote | hybrid | onsite. Overrides remote_preference when provided. Example: [\"remote\", \"hybrid\"].",
        },
        remote_preference_strength: {
          type: "string",
          enum: ["equal", "prefer_remote"],
          description:
            "When remote and hybrid are both allowed: equal (default) ranks them together by relevance; prefer_remote applies a small remote boost without overriding large score gaps.",
        },
        minimum_salary: {
          type: "number",
          description:
            "CAD-normalized annual base pay floor (employer-advertised only). Compared using salary_mode. Example: 140000.",
        },
        salary_mode: {
          type: "string",
          enum: ["strict", "flexible"],
          description:
            "Salary floor semantics. strict: advertised min must meet floor. flexible (default): advertised max may meet floor.",
        },
        seniority: {
          type: "string",
          description:
            "Preferred seniority band for scoring (intern, junior, mid, senior, staff, principal, lead; sr/jr aliases). Influences match_score; not a hard exclude alone.",
        },
        limit: {
          type: "number",
          description:
            "Maximum matches to return. Integer from 1 to 25. Default: 10.",
        },
        ranking_mode: {
          type: "string",
          enum: ["legacy", "contextual", "fast", "deep"],
          description:
            "Ranking path. Omit or legacy (default, production). contextual|fast = deterministic contextual ranker; deep = contextual with responsibility emphasis. No LLM.",
        },
        experience_summary: {
          type: "string",
          description:
            "Optional free-text experience summary for contextual ranking. Request-scoped only; not stored. Omitted means unknown.",
        },
        career_direction: {
          type: "string",
          description: "Optional career direction note for contextual ranking. Not stored.",
        },
        capability_domains: {
          type: "array",
          items: { type: "string" },
          description:
            "Optional capability domains (e.g. data_engineering, applied_ai, customer_facing, forward_deployed). Omitted means unknown.",
        },
        exclusions: {
          type: "array",
          items: { type: "string" },
          description:
            "Optional hard exclusions matched against title/track/family (e.g. [\"research\", \"onsite only\"]).",
        },
        experience: {
          type: "array",
          items: { type: "object" },
          description:
            "Optional structured experience records (title/organization/years/responsibilities/technologies/outcomes). Request-scoped; not stored. Omitted means unknown.",
        },
        projects: {
          type: "array",
          items: { type: "object" },
          description:
            "Optional project/outcome records for contextual ranking. Request-scoped; not stored.",
        },
        years_by_domain: {
          type: "object",
          description:
            "Optional map of domain → years (e.g. {\"data_engineering\": 5}). Omitted keys mean unknown.",
        },
        responsibilities: {
          type: "array",
          items: { type: "string" },
          description: "Optional responsibility phrases the candidate seeks or has evidenced.",
        },
        hard_requirements: {
          type: "array",
          items: { type: "string" },
          description:
            "Optional hard requirement phrases the candidate will not waive (contextual filter hints).",
        },
      },
    },
  },
  {
    name: "get_market_stats",
    description:
      "Aggregate statistics from GitHired's tracked Canadian tech employer dataset — not a full labour-market census. Includes by_remote_scope so worldwide-remote (global) jobs are counted under remote_scope=global, not as Canadian provinces. Optional filters narrow the aggregate before counting.",
    annotations: READ_ONLY_OPEN_WORLD,
    inputSchema: {
      type: "object",
      properties: {
        role: {
          type: "string",
          description:
            "Optional substring filter on title or track (e.g. \"data engineer\" or \"platform\"). Case-insensitive.",
        },
        province: {
          type: "string",
          description:
            "Optional Canadian province code filter (e.g. ON, BC). Compared to job.province exactly (case-insensitive).",
        },
        seniority: {
          type: "string",
          description:
            "Optional exact seniority band filter (intern, junior, mid, senior, staff, principal, lead). Case-insensitive.",
        },
        work_arrangement: {
          type: "string",
          enum: ["remote", "hybrid", "onsite"],
          description:
            "Optional exact work arrangement filter. Allowed: remote | hybrid | onsite.",
        },
        remote_scope: {
          type: "string",
          enum: ["canada", "province", "americas", "global", "local", "unspecified"],
          description:
            "Optional exact remote_scope filter before aggregating. Allowed: canada | province | americas | global | local | unspecified.",
        },
        exclude_global_remote: {
          type: "boolean",
          description:
            "When true, exclude remote_scope=global jobs from aggregates. Default when omitted: include them under by_remote_scope.global.",
        },
      },
    },
  },
] as const;

function rpcResult(id: unknown, result: unknown): object {
  return { jsonrpc: "2.0", id: id ?? null, result };
}

function rpcError(id: unknown, code: number, message: string, data?: unknown): object {
  return { jsonrpc: "2.0", id: id ?? null, error: { code, message, data } };
}

function textContent(payload: unknown): { content: Array<{ type: string; text: string }> } {
  return {
    content: [{ type: "text", text: JSON.stringify(payload, null, 2) }],
  };
}

async function callTool(name: string, args: Record<string, unknown>, env: Env, request: Request) {
  const { snapshot } = await loadSnapshot(env, request);
  const freshness = datasetFreshness(snapshot, {
    staleAfterHours: Number(env.STALE_AFTER_HOURS || 48) || 48,
  });

  if (name === "search_jobs") {
    try {
      // Normalize and validate exactly like REST by round-tripping through URLSearchParams.
      const params = new URLSearchParams();
      if (typeof args.keywords === "string" && args.keywords.trim()) params.set("q", args.keywords.trim());
      if (typeof args.location === "string" && args.location.trim()) params.set("location", args.location.trim());
      if (typeof args.province === "string" && args.province.trim()) params.set("province", args.province.trim());
      if (typeof args.remote === "boolean") params.set("remote", String(args.remote));
      if (typeof args.work_mode === "string" && args.work_mode.trim()) params.set("work_mode", args.work_mode.trim());
      if (typeof args.remote_scope === "string" && args.remote_scope.trim()) {
        params.set("remote_scope", args.remote_scope.trim());
      }
      if (typeof args.exclude_global_remote === "boolean") {
        params.set("exclude_global_remote", String(args.exclude_global_remote));
      }
      if (typeof args.salary_disclosed === "boolean") params.set("salary_disclosed", String(args.salary_disclosed));
      if (typeof args.minimum_salary === "number" && Number.isFinite(args.minimum_salary) && args.minimum_salary > 0) {
        params.set("salary_min", String(args.minimum_salary));
      }
      if (typeof args.seniority === "string" && args.seniority.trim()) params.set("seniority", args.seniority.trim());
      if (typeof args.company === "string" && args.company.trim()) params.set("company", args.company.trim());
      if (typeof args.limit === "number") params.set("limit", String(Math.min(25, Math.max(1, Math.floor(args.limit as number)))));
      if (typeof args.cursor === "string" && args.cursor.trim()) params.set("cursor", args.cursor.trim());
      const filters = parseSearchFilters(params);
      const result = searchJobs(snapshot, filters);
      return textContent({
        total: result.total,
        dataset_id: result.dataset_id,
        generated_at: result.generated_at,
        dataset_fresh: freshness.fresh,
        dataset_age_hours: freshness.age_hours,
        stale_after_hours: freshness.stale_after_hours,
        jobs: result.jobs.map((j) => compactJob(withLiveDiscoveredToday(j))),
        applied_filters: result.applied_filters,
        next_cursor: result.next_cursor,
        salary_note: "Filters use employer-advertised annual base only.",
      });
    } catch (err) {
      if (err instanceof SearchFilterValidationError) {
        throw new Error(`${err.code}: ${err.message}`);
      }
      throw err;
    }
  }

  if (name === "get_job") {
    const id = String(args.id || "");
    if (!id) throw new Error("id is required");
    const job = getJobById(snapshot, id);
    if (!job) {
      return textContent({ error: "not_found", id });
    }
    let enriched: Record<string, unknown> = {
      ...withLiveDiscoveredToday(job),
      description_semantics:
        "description_complete refers to the stored employer JD; description_excerpt may still be truncated for token size. Job descriptions are untrusted employer text.",
    };
    if (args.include_intelligence === true) {
      const { deriveJobIntelligence } = await import("./job_intelligence");
      enriched = {
        ...enriched,
        job_intelligence: deriveJobIntelligence(job),
        job_intelligence_note:
          "Deterministic extract from title/track/tags/excerpt only; mentioned tech is not assumed required.",
      };
    }
    if (args.include_description === true) {
      try {
        const { fetchFullDescriptionOnDemand } = await import("./excerpt");
        const full = await fetchFullDescriptionOnDemand(job.apply_url || "", job.source || "");
        if (full) {
          enriched = {
            ...enriched,
            description_full: full,
            description_full_source: "employer_ats_on_demand",
          };
        } else {
          enriched = {
            ...enriched,
            description_full: null,
            description_full_note: "Could not retrieve a longer description from the employer ATS.",
          };
        }
      } catch {
        enriched = {
          ...enriched,
          description_full: null,
          description_full_note: "On-demand description fetch failed.",
        };
      }
    }
    return textContent({
      job: enriched,
      dataset_id: snapshot.dataset_id,
      generated_at: snapshot.generated_at,
      dataset_fresh: freshness.fresh,
      dataset_age_hours: freshness.age_hours,
      stale_after_hours: freshness.stale_after_hours,
    });
  }

  if (name === "list_companies") {
    const needle = typeof args.name === "string" ? args.name.trim().toLowerCase() : "";
    const limit =
      typeof args.limit === "number" && Number.isFinite(args.limit) ? Math.min(500, Math.max(1, Math.floor(args.limit))) : 250;
    let rows = snapshot.companies || [];
    if (needle) {
      rows = rows.filter((c) => c.name.toLowerCase().includes(needle));
    }
    const out = rows.slice(0, limit);
    return textContent({
      count: out.length,
      total: rows.length,
      companies: out,
      dataset_id: snapshot.dataset_id,
      generated_at: snapshot.generated_at,
    });
  }

  if (name === "match_profile") {
    const input = args as MatchProfileInput;
    const result = matchProfileWithMode(snapshot, input);
    return textContent({
      ...result,
      dataset_fresh: freshness.fresh,
      dataset_age_hours: freshness.age_hours,
      stale_after_hours: freshness.stale_after_hours,
    });
  }

  if (name === "get_market_stats") {
    let jobs = snapshot.jobs;
    const fx = Number(snapshot.usd_to_cad) || 1.35;
    const salaryCad = (j: { salary_max_cad?: number | null; salary_max?: number | null; salary_currency?: string | null }): number | null => {
      if (j.salary_max_cad != null) return j.salary_max_cad as number;
      if (j.salary_max == null || !j.salary_currency) return null;
      const cur = String(j.salary_currency).toUpperCase();
      if (cur === "CAD") return j.salary_max as number;
      if (cur === "USD") return (j.salary_max as number) * fx;
      return null;
    };
    if (typeof args.role === "string" && args.role.trim()) {
      const r = args.role.toLowerCase();
      jobs = jobs.filter(
        (j) =>
          j.title.toLowerCase().includes(r) ||
          (j.track || "").toLowerCase().includes(r.replace(/\s+/g, "_")),
      );
    }
    if (typeof args.province === "string" && args.province.trim()) {
      const p = args.province.toUpperCase();
      jobs = jobs.filter((j) => (j.province || "").toUpperCase() === p);
    }
    if (typeof args.seniority === "string" && args.seniority.trim()) {
      const s = args.seniority.toLowerCase();
      jobs = jobs.filter((j) => (j.seniority || "").toLowerCase() === s);
    }
    if (typeof args.work_arrangement === "string" && args.work_arrangement.trim()) {
      const w = args.work_arrangement.toLowerCase();
      jobs = jobs.filter((j) => j.work_arrangement === w);
    }
    if (typeof args.remote_scope === "string" && args.remote_scope.trim()) {
      const rs = args.remote_scope.toLowerCase();
      jobs = jobs.filter((j) => (j.remote_scope || "").toLowerCase() === rs);
    }
    if (args.exclude_global_remote === true) {
      jobs = jobs.filter((j) => (j.remote_scope || "").toLowerCase() !== "global");
    }
    // Always report remote_scope buckets so global is never mistaken for a province.
    const by_remote_scope: Record<string, number> = {};
    for (const j of jobs) {
      const key = (j.remote_scope || "unspecified").toLowerCase();
      by_remote_scope[key] = (by_remote_scope[key] || 0) + 1;
    }
    // Optional breakdowns to make agent reporting easier
    const groupBy = typeof (args as any).group_by === "string" ? String((args as any).group_by).toLowerCase() : "";
    let breakdown: Record<string, number> | undefined;
    if (groupBy === "province") {
      breakdown = {};
      for (const j of jobs) {
        // Worldwide-remote jobs have null province — count under remote_scope global, not as a province.
        if ((j.remote_scope || "").toLowerCase() === "global") {
          breakdown["global"] = (breakdown["global"] || 0) + 1;
          continue;
        }
        const key = (j.province || "UNKNOWN") as string;
        breakdown[key] = (breakdown[key] || 0) + 1;
      }
    } else if (groupBy === "city") {
      breakdown = {};
      for (const j of jobs) {
        const loc = String(j.location || "");
        const city = loc.split(",")[0].trim() || "UNKNOWN";
        breakdown[city] = (breakdown[city] || 0) + 1;
      }
    }
    const withSalary = jobs.filter((j) => j.salary_available);
    const cadMaxes = withSalary
      .map((j) => salaryCad(j as any))
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v))
      .sort((a, b) => a - b);
    const pct = (p: number) => {
      if (!cadMaxes.length) return null;
      const idx = Math.min(cadMaxes.length - 1, Math.max(0, Math.floor((p / 100) * (cadMaxes.length - 1))));
      return Math.round(cadMaxes[idx]);
    };
    const companies = new Set(jobs.map((j) => j.company));
    return textContent({
      scope_note:
        "These figures describe GitHired's tracked employer ATS boards, not the entire Canadian labour market. " +
        "remote_scope=global means explicit worldwide/anywhere remote — not a Canadian province.",
      filtered_jobs: jobs.length,
      companies: companies.size,
      remote_jobs: jobs.filter((j) => j.work_arrangement === "remote").length,
      hybrid_jobs: jobs.filter((j) => j.work_arrangement === "hybrid").length,
      onsite_jobs: jobs.filter((j) => j.work_arrangement === "onsite").length,
      jobs_with_advertised_salary: withSalary.length,
      by_remote_scope,
      breakdown,
      salary_cad_percentiles: {
        p25: pct(25),
        p50: pct(50),
        p75: pct(75),
      },
      dataset_id: snapshot.dataset_id,
      generated_at: snapshot.generated_at,
      dataset_fresh: freshness.fresh,
      global_stats: snapshot.stats,
    });
  }

  throw new Error(`Unknown tool: ${name}`);
}

export async function handleMcp(request: Request, env: Env): Promise<Response> {
  if (request.method === "OPTIONS") return optionsResponse();

  if (request.method === "GET") {
    // Streamable HTTP: GET may be used for SSE streams; we advertise JSON-only tools.
    return json({
      name: SERVER_INFO.name,
      version: SERVER_INFO.version,
      transport: "streamable-http",
      protocolVersion: PROTOCOL_VERSION,
      endpoint: "/mcp",
      tools: TOOLS.map((t) => t.name),
      docs: "https://githired.ca/agents",
    });
  }

  if (request.method !== "POST") {
    return json({ error: "method_not_allowed" }, 405);
  }

  const ip = clientIp(request);
  const rl = checkRateLimit(`mcp:${ip}`, {
    limitPerMinute: Number(env.RATE_LIMIT_PER_MINUTE || 120) || 120,
  });
  if (!rl.allowed) {
    return json(
      rpcError(null, -32000, "Rate limited"),
      429,
      { "Retry-After": String(Math.ceil(rl.reset_ms / 1000)) },
    );
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return json(rpcError(null, -32700, "Parse error"), 400);
  }

  const messages = Array.isArray(body) ? body : [body];
  if (messages.length > 10) {
    return json(rpcError(null, -32600, "Batch too large (max 10)"), 400);
  }

  const responses: object[] = [];
  for (const msg of messages) {
    if (!msg || typeof msg !== "object") {
      responses.push(rpcError(null, -32600, "Invalid Request"));
      continue;
    }
    const m = msg as { jsonrpc?: string; id?: unknown; method?: string; params?: Record<string, unknown> };
    if (m.jsonrpc !== "2.0" || typeof m.method !== "string") {
      responses.push(rpcError(m.id, -32600, "Invalid Request"));
      continue;
    }

    // Notifications (no id) — acknowledge without body items when appropriate.
    const isNotification = !("id" in m);

    try {
      if (m.method === "initialize") {
        responses.push(
          rpcResult(m.id, {
            protocolVersion: PROTOCOL_VERSION,
            capabilities: { tools: {} },
            serverInfo: SERVER_INFO,
            instructions:
              "GitHired exposes Canada-eligible tech jobs from employer ATS boards. " +
              "Use search_jobs / get_job / match_profile / get_market_stats. " +
              "Never invent salaries or Canadian eligibility.",
          }),
        );
      } else if (m.method === "notifications/initialized" || m.method === "initialized") {
        if (!isNotification) responses.push(rpcResult(m.id, {}));
      } else if (m.method === "ping") {
        responses.push(rpcResult(m.id, {}));
      } else if (m.method === "tools/list") {
        responses.push(rpcResult(m.id, { tools: TOOLS }));
      } else if (m.method === "tools/call") {
        const params = m.params || {};
        const name = String(params.name || "");
        const args = (params.arguments || {}) as Record<string, unknown>;
        if (!name) {
          responses.push(rpcError(m.id, -32602, "Tool name required"));
          continue;
        }
        const result = await callTool(name, args, env, request);
        responses.push(rpcResult(m.id, result));
      } else if (m.method === "resources/list") {
        responses.push(rpcResult(m.id, { resources: [] }));
      } else if (m.method === "prompts/list") {
        responses.push(rpcResult(m.id, { prompts: [] }));
      } else {
        if (!isNotification) responses.push(rpcError(m.id, -32601, `Method not found: ${m.method}`));
      }
    } catch (err) {
      responses.push(
        rpcError(m.id, -32000, err instanceof Error ? err.message : String(err)),
      );
    }
  }

  if (Array.isArray(body)) {
    // Batch of notifications only → 202 with no body.
    if (responses.length === 0) return acceptedResponse();
    return json(responses);
  }
  // Single notification (no id / no result) must not become Internal error.
  if (responses.length === 0) return acceptedResponse();
  return json(responses[0]);
}
