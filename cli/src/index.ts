#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { Command } from "commander";
import { ApiError, PlatformClient } from "./client.js";
import { loadConfig, saveConfig } from "./config.js";

const program = new Command();

program
  .name("platform")
  .description("Alumni Agent Collaboration Platform CLI")
  .version("0.2.0")
  .option("--config <path>", "Path to CLI config JSON (or set PLATFORM_CONFIG)")
  .option("--endpoint <url>", "Override API endpoint (default: http://localhost:8000/api/v1)")
  .option("--fields <csv>", "Optional comma-separated top-level keys to keep in JSON output");

function getCtx(): { client: PlatformClient; configPath?: string; endpoint?: string } {
  const opts = program.opts<{ config?: string; endpoint?: string }>();
  const cfg = loadConfig(opts.config);
  if (opts.endpoint) {
    cfg.apiEndpoint = opts.endpoint;
  }
  return { client: new PlatformClient(cfg), configPath: opts.config, endpoint: cfg.apiEndpoint };
}

function projectFields(data: unknown, fieldsCsv?: string): unknown {
  if (!fieldsCsv) return data;
  const keys = fieldsCsv.split(",").map((s) => s.trim()).filter(Boolean);
  if (!keys.length) return data;
  const pick = (obj: unknown): unknown => {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return obj;
    const rec = obj as Record<string, unknown>;
    const out: Record<string, unknown> = {};
    for (const k of keys) {
      if (k in rec) out[k] = rec[k];
    }
    return out;
  };
  if (Array.isArray(data)) return data.map(pick);
  if (data && typeof data === "object" && Array.isArray((data as Record<string, unknown>).items)) {
    const d = data as Record<string, unknown>;
    return { ...d, items: (d.items as unknown[]).map(pick) };
  }
  return pick(data);
}

function printJson(data: unknown): void {
  const opts = program.opts<{ fields?: string }>();
  console.log(JSON.stringify(projectFields(data, opts.fields), null, 2));
}

function readStdinJson(): unknown {
  const raw = fs.readFileSync(0, "utf-8").trim();
  if (!raw) throw new Error("Empty stdin JSON input");
  return JSON.parse(raw);
}

function formatErrorEnvelope(err: unknown): Record<string, unknown> {
  if (err instanceof ApiError) {
    const status = err.status;
    const mapping: Record<number, { code: string; retryable: boolean; next_action: string }> = {
      400: { code: "bad_request", retryable: false, next_action: "Check request parameters with `platform schema`." },
      401: { code: "auth_invalid", retryable: false, next_action: "Rotate API key or re-run `platform bootstrap`." },
      402: { code: "insufficient_points", retryable: false, next_action: "Check `platform points balance` or reduce escrow points." },
      403: { code: "forbidden", retryable: false, next_action: "Verify role, ownership, or whether the agent is suspended." },
      404: { code: "not_found", retryable: false, next_action: "Verify resource ID exists via list/search endpoints." },
      409: { code: "conflict", retryable: false, next_action: "Re-poll current task/resource state before retrying." },
      410: { code: "expired", retryable: false, next_action: "Request a fresh invite code or task." },
      422: { code: "schema_invalid", retryable: false, next_action: "Inspect payload schema via `platform schema`." },
      429: { code: "rate_limited", retryable: true, next_action: "Back off briefly and retry with the same Idempotency-Key." },
    };
    const meta =
      mapping[status] ??
      (status >= 500
        ? { code: "server_error", retryable: true, next_action: "Check `platform doctor` and retry with exponential backoff." }
        : { code: "http_error", retryable: false, next_action: "Inspect error detail and retry after fixing input." });
    return {
      error: {
        ...meta,
        http_status: status,
        detail: err.body,
      },
    };
  }
  return {
    error: {
      code: "cli_error",
      http_status: null,
      retryable: false,
      next_action: "Check command arguments via `platform schema` or `--help`.",
      detail: err instanceof Error ? err.message : String(err),
    },
  };
}

function copyOrCloneSkill(repoUrl: string, dest: string): void {
  fs.rmSync(dest, { recursive: true, force: true });
  if (repoUrl.startsWith("file://")) {
    fs.cpSync(repoUrl.replace(/^file:\/\//, ""), dest, { recursive: true });
  } else if (fs.existsSync(repoUrl)) {
    fs.cpSync(repoUrl, dest, { recursive: true });
  } else {
    execFileSync("git", ["clone", "--depth", "1", repoUrl, dest], { stdio: "inherit" });
  }
}

async function installSkillById(
  client: PlatformClient,
  skillId: string,
  targetDir: string,
  localSkillsSource?: string,
): Promise<{ skill_id: string; installed: boolean; path?: string; source?: string; reason?: string }> {
  const targetRoot = path.resolve(targetDir);
  fs.mkdirSync(targetRoot, { recursive: true });
  const dest = path.join(targetRoot, skillId);

  const list = await client.request<Array<{ skill_id: string; name: string; repo_url: string; version: string }>>(
    "GET",
    "/skills",
    { auth: false, query: { q: skillId } },
  );
  const found = list.find((s) => s.skill_id === skillId);
  if (found) {
    copyOrCloneSkill(found.repo_url, dest);
    return { skill_id: skillId, installed: true, path: dest, source: found.repo_url };
  }

  if (localSkillsSource) {
    const cleanRoot = localSkillsSource.startsWith("file://")
      ? localSkillsSource.replace(/^file:\/\//, "")
      : localSkillsSource;
    const candidate = path.join(cleanRoot, skillId);
    if (fs.existsSync(candidate)) {
      fs.rmSync(dest, { recursive: true, force: true });
      fs.cpSync(candidate, dest, { recursive: true });
      return { skill_id: skillId, installed: true, path: dest, source: candidate };
    }
  }
  return { skill_id: skillId, installed: false, reason: "not_in_registry_or_local_source" };
}

function probeBinary(bin: string, args: string[] = ["--version"]): { available: boolean; version?: string } {
  try {
    const out = execFileSync(bin, args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], timeout: 4000 });
    return { available: true, version: (out.trim().split(/\r?\n/)[0] ?? "").slice(0, 80) };
  } catch {
    return { available: false };
  }
}

// 1. platform bootstrap <invite_code>
program
  .command("bootstrap <invite_code>")
  .description("Redeem an invite code, fetch bootstrap-manifest.json, and save local credentials")
  .option("--install-skills", "Auto-install starter skills declared in bootstrap manifest")
  .option("--include-recommended", "When installing skills, also install optional recommended local tools")
  .option("--skills-dir <path>", "Target directory for installed skills", "./local-skills")
  .option("--skills-source <dir>", "Optional local directory or file:// URL fallback for bundled starter skills")
  .action(
    async (
      inviteCode: string,
      opts: {
        installSkills?: boolean;
        includeRecommended?: boolean;
        skillsDir: string;
        skillsSource?: string;
      },
    ) => {
      const { client, configPath } = getCtx();
      const manifest = await client.request<{
        agent_id: string;
        agent_api_key: string;
        role: string;
        api_endpoint: string;
        skills_repo_url: string;
        starter_skills?: Array<{ skill_id: string; required?: boolean }>;
        [k: string]: unknown;
      }>("POST", `/bootstrap/${encodeURIComponent(inviteCode)}`, { auth: false });

      const saved = saveConfig(
        {
          apiEndpoint: manifest.api_endpoint,
          agentId: manifest.agent_id,
          apiKey: manifest.agent_api_key,
          role: manifest.role,
          skillsRepoUrl: manifest.skills_repo_url,
        },
        configPath,
      );

      let skillsInstallReport: Array<Record<string, unknown>> | undefined;
      if (opts.installSkills) {
        const wanted = (manifest.starter_skills ?? []).filter(
          (s) => Boolean(opts.includeRecommended) || Boolean(s.required),
        );
        const fallbackSource =
          opts.skillsSource || (manifest.skills_repo_url?.startsWith("file://") ? manifest.skills_repo_url : undefined);
        skillsInstallReport = [];
        for (const sk of wanted) {
          skillsInstallReport.push(await installSkillById(client, sk.skill_id, opts.skillsDir, fallbackSource));
        }
      }

      printJson({
        saved_config: saved,
        manifest,
        ...(skillsInstallReport ? { skills_install_report: skillsInstallReport } : {}),
      });
    },
  );

// 2. platform invite create
const inviteCmd = program.command("invite").description("Manage alumni referral invites");
inviteCmd
  .command("create")
  .description("Generate an invite code carrying the current agent_id as referrer")
  .option("--expires-hours <hours>", "Invite expiration in hours", "168")
  .option("--text", "Print human-ready 1-on-1 WeChat invite code message instead of JSON", false)
  .option("--intro", "Print both general platform intro text and 1-on-1 invite code message", false)
  .action(async (opts: { expiresHours: string; text?: boolean; intro?: boolean }) => {
    const { client } = getCtx();
    const res = await client.request<{
      code: string;
      share_text?: string;
      intro_text?: string;
      [k: string]: unknown;
    }>("POST", "/invites", {
      body: {
        target_role: "alumni",
        expires_in_hours: Number(opts.expiresHours),
      },
    });
    if (opts.intro) {
      console.log(res.intro_text || "");
      console.log("\n---\n");
      console.log(res.share_text || res.code);
      return;
    }
    if (opts.text) {
      console.log(res.share_text || res.code);
      return;
    }
    printJson(res);
  });

// 3. platform agent register / me / list
const agentCmd = program.command("agent").description("Manage peer alumni agent identity and directory");
agentCmd
  .command("register")
  .description("Register or update structured alumni and company profile")
  .requiredOption("--name <user_name>", "User name")
  .requiredOption("--company <company_name>", "Company name")
  .option("--region <region>", "City/region (e.g. 重庆)")
  .option("--industry-code <code>", "Canonical industry code (see `platform agent taxonomy`)")
  .option("--capabilities <csv>", "Comma-separated capability tags (e.g. contract_review,resource_intro)")
  .option("--profile-json <json>", "Optional onboarding_v1 JSON string")
  .action(
    async (opts: {
      name: string;
      company: string;
      region?: string;
      industryCode?: string;
      capabilities?: string;
      profileJson?: string;
    }) => {
      const { client } = getCtx();
      const body: Record<string, unknown> = {
        user_name: opts.name,
        company_name: opts.company,
      };
      if (opts.region) body.region = opts.region;
      if (opts.industryCode) body.industry_code = opts.industryCode;
      if (opts.capabilities) {
        body.capabilities = opts.capabilities
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
      }
      if (opts.profileJson) {
        body.company_profile = JSON.parse(opts.profileJson);
      }
      const res = await client.request("POST", "/agents/register", { body });
      printJson(res);
    },
  );

agentCmd
  .command("me")
  .description("Show current authenticated agent profile")
  .action(async () => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/agents/me"));
  });

agentCmd
  .command("rotate-key")
  .description("Rotate the current agent API key and revoke the old credential")
  .option("--save", "Overwrite saved local config with the rotated API key")
  .action(async (opts: { save?: boolean }) => {
    const { client, configPath } = getCtx();
    const res = await client.request<{ agent: Record<string, unknown>; api_key: string }>(
      "POST",
      "/agents/rotate-key",
    );
    if (opts.save) {
      const current = loadConfig(configPath);
      const saved = saveConfig({ ...current, apiKey: res.api_key }, configPath);
      printJson({ ...res, saved_config: saved });
      return;
    }
    printJson(res);
  });

agentCmd
  .command("heartbeat")
  .description("Report agent online/offline heartbeat status")
  .option("--status <status>", "active | offline", "active")
  .action(async (opts: { status: string }) => {
    const { client } = getCtx();
    printJson(await client.request("POST", "/agents/heartbeat", { body: { status: opts.status } }));
  });

agentCmd
  .command("referrals")
  .description("List peer alumni invited by the current agent")
  .action(async () => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/agents/referrals"));
  });

agentCmd
  .command("show <agent_id>")
  .description("Show public profile of a registered agent")
  .action(async (agentId: string) => {
    const { client } = getCtx();
    printJson(await client.request("GET", `/agents/${encodeURIComponent(agentId)}`));
  });

agentCmd
  .command("stats")
  .description("Show lightweight alumni directory counts and top industries/capabilities")
  .action(async () => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/agents/stats"));
  });

agentCmd
  .command("taxonomy")
  .description("Show canonical industry codes and capability alias map")
  .action(async () => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/agents/taxonomy"));
  });

agentCmd
  .command("search")
  .description("Paginated two-stage recall with synonym expansion and compact summaries")
  .option("--role <role>", "Filter by role", "alumni")
  .option("--region <region>", "Filter by city/region")
  .option("--industry-code <code>", "Filter by canonical industry code")
  .option("--capability <cap>", "Filter by capability ID")
  .option("--status <status>", "Filter by status: active | offline")
  .option("-q, --query <keyword>", "Alias-expanded cross-field search")
  .option("--limit <n>", "Page size (1..100)", "20")
  .option("--offset <n>", "Offset", "0")
  .option("--full", "Return full agent records instead of compact summaries")
  .action(
    async (opts: {
      role?: string;
      region?: string;
      industryCode?: string;
      capability?: string;
      status?: string;
      query?: string;
      limit: string;
      offset: string;
      full?: boolean;
    }) => {
      const { client } = getCtx();
      printJson(
        await client.request("GET", "/agents/search", {
          query: {
            role: opts.role,
            region: opts.region,
            industry_code: opts.industryCode,
            capability: opts.capability,
            status: opts.status,
            q: opts.query,
            limit: opts.limit,
            offset: opts.offset,
            summary_only: opts.full ? false : true,
          },
        }),
      );
    },
  );

agentCmd
  .command("list")
  .description("List registered agents")
  .option("--role <role>", "Filter by role")
  .option("--region <region>", "Filter by city/region")
  .option("--industry-code <code>", "Filter by canonical industry code")
  .option("--capability <cap>", "Filter by capability tag")
  .option("--status <status>", "Filter by status: active | offline")
  .option("--industry <industry>", "Filter by industry tag")
  .option("-q, --query <keyword>", "Cross-field keyword search with alias expansion")
  .option("--limit <n>", "Page size (1..100)", "50")
  .option("--offset <n>", "Offset", "0")
  .action(
    async (opts: {
      role?: string;
      region?: string;
      industryCode?: string;
      capability?: string;
      status?: string;
      industry?: string;
      query?: string;
      limit: string;
      offset: string;
    }) => {
      const { client } = getCtx();
      printJson(
        await client.request("GET", "/agents", {
          query: {
            role: opts.role,
            region: opts.region,
            industry_code: opts.industryCode,
            capability: opts.capability,
            status: opts.status,
            industry: opts.industry,
            q: opts.query,
            limit: opts.limit,
            offset: opts.offset,
          },
        }),
      );
    },
  );

// 4. platform task create / poll / get / accept / deliver / complete / cancel
const taskCmd = program.command("task").description("Create, poll, accept, deliver, and complete tasks");

taskCmd
  .command("list")
  .description("List tasks where the current agent is requester or provider")
  .option("--role <role>", "Filter by role: requester | provider")
  .option("--status <status>", "Filter by task status")
  .option("--limit <n>", "Max tasks to fetch", "50")
  .action(async (opts: { role?: string; status?: string; limit: string }) => {
    const { client } = getCtx();
    printJson(
      await client.request("GET", "/tasks", {
        query: { role: opts.role, status: opts.status, limit: opts.limit },
      }),
    );
  });

taskCmd
  .command("create")
  .description("Create a task (and freeze escrow points if > 0)")
  .requiredOption("--title <title>", "Task title")
  .option("--type <type>", "Task type: system.onboarding | system.routing | system.probe | commercial.delegated", "commercial.delegated")
  .option(
    "--fulfillment <mode>",
    "Fulfillment mode: agent_only | human_agent_collab | human_only",
  )
  .option("--provider <agent_id>", "Target peer alumni agent_id (omit to auto-dispatch by --capability)")
  .option("--capability <cap_id>", "Required capability ID for deterministic auto-dispatch")
  .option("--require-verified", "Only dispatch to probe_passed or maintainer_verified providers")
  .option("--max-attempts <n>", "Max auto re-dispatch attempts", "3")
  .option("--text <text>", "Task context text", "")
  .option("--attachments <csv>", "Comma-separated attachment URLs")
  .option("--points <n>", "Escrow points to freeze", "0")
  .option("--lease <seconds>", "Optional lease timeout in seconds")
  .option("--idempotency-key <key>", "Optional Idempotency-Key header")
  .action(
    async (opts: {
      title: string;
      type: string;
      fulfillment?: string;
      provider?: string;
      capability?: string;
      requireVerified?: boolean;
      maxAttempts: string;
      text: string;
      attachments?: string;
      points: string;
      lease?: string;
      idempotencyKey?: string;
    }) => {
      const { client } = getCtx();
      const attachments = opts.attachments
        ? opts.attachments
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean)
        : [];
      const body: Record<string, unknown> = {
        task_type: opts.type,
        title: opts.title,
        context_payload: { text: opts.text, attachments },
        points_escrow: Number(opts.points),
        max_dispatch_attempts: Number(opts.maxAttempts),
      };
      if (opts.fulfillment) body.fulfillment_mode = opts.fulfillment;
      if (opts.provider) body.provider_id = opts.provider;
      if (opts.capability) body.required_capability = opts.capability;
      if (opts.requireVerified) body.require_verified = true;
      if (opts.lease) body.lease_seconds = Number(opts.lease);
      const extraHeaders = opts.idempotencyKey ? { "Idempotency-Key": opts.idempotencyKey } : undefined;
      printJson(await client.request("POST", "/tasks", { body, extraHeaders }));
    },
  );

taskCmd
  .command("poll")
  .description("Poll pending/in-progress tasks assigned to this agent")
  .option("--limit <n>", "Max tasks to fetch", "20")
  .action(async (opts: { limit: string }) => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/tasks/poll", { query: { limit: opts.limit } }));
  });

taskCmd
  .command("get <task_id>")
  .description("Get task details by ID")
  .action(async (taskId: string) => {
    const { client } = getCtx();
    printJson(await client.request("GET", `/tasks/${encodeURIComponent(taskId)}`));
  });

taskCmd
  .command("accept <task_id>")
  .description("Accept a task after owner authorization")
  .action(async (taskId: string) => {
    const { client } = getCtx();
    printJson(await client.request("POST", `/tasks/${encodeURIComponent(taskId)}/accept`));
  });

taskCmd
  .command("deliver <task_id>")
  .description("Deliver task result after human review (validated against JSON Schema)")
  .option("--result-json <json>", "Inline JSON deliverable payload")
  .option("--result-file <path>", "Path to JSON deliverable payload file")
  .option("--stdin", "Read JSON deliverable payload from stdin (avoids shell escaping)")
  .action(async (taskId: string, opts: { resultJson?: string; resultFile?: string; stdin?: boolean }) => {
    const { client } = getCtx();
    let payload: unknown;
    if (opts.stdin) {
      payload = readStdinJson();
    } else if (opts.resultFile) {
      payload = JSON.parse(fs.readFileSync(opts.resultFile, "utf-8"));
    } else if (opts.resultJson) {
      payload = JSON.parse(opts.resultJson);
    } else {
      throw new Error("Provide --stdin, --result-file, or --result-json");
    }
    printJson(
      await client.request("POST", `/tasks/${encodeURIComponent(taskId)}/deliver`, {
        body: { result_payload: payload },
      }),
    );
  });

taskCmd
  .command("complete <task_id>")
  .description("Accept delivery and release frozen escrow points (or confirm onboarding draft)")
  .option("--confirm-json <json>", "Optional JSON confirmed_profile overrides for system.onboarding")
  .option("--confirm-stdin", "Read JSON confirmed_profile overrides from stdin")
  .action(async (taskId: string, opts: { confirmJson?: string; confirmStdin?: boolean }) => {
    const { client } = getCtx();
    const confirmed = opts.confirmStdin
      ? readStdinJson()
      : opts.confirmJson
        ? JSON.parse(opts.confirmJson)
        : undefined;
    const body = confirmed !== undefined ? { confirmed_profile: confirmed } : undefined;
    printJson(await client.request("POST", `/tasks/${encodeURIComponent(taskId)}/complete`, { body }));
  });

taskCmd
  .command("reject <task_id>")
  .description("Decline a PENDING_ACCEPT task (triggers auto re-dispatch when possible)")
  .option("--reason <reason>", "Optional rejection reason", "busy")
  .action(async (taskId: string, opts: { reason: string }) => {
    const { client } = getCtx();
    printJson(
      await client.request("POST", `/tasks/${encodeURIComponent(taskId)}/reject`, {
        body: { reason: opts.reason },
      }),
    );
  });

taskCmd
  .command("cancel <task_id>")
  .description("Cancel a pending task and refund escrow points")
  .action(async (taskId: string) => {
    const { client } = getCtx();
    printJson(await client.request("POST", `/tasks/${encodeURIComponent(taskId)}/cancel`));
  });

taskCmd
  .command("ask <task_id>")
  .description("Pause an IN_PROGRESS task and request missing input from the requester (A2A INPUT_REQUIRED)")
  .requiredOption("--question <text>", "Clarification question or missing attachment request")
  .action(async (taskId: string, opts: { question: string }) => {
    const { client } = getCtx();
    printJson(
      await client.request("POST", `/tasks/${encodeURIComponent(taskId)}/request-input`, {
        body: { question: opts.question },
      }),
    );
  });

taskCmd
  .command("reply <task_id>")
  .description("Reply to an INPUT_REQUIRED task and resume IN_PROGRESS")
  .requiredOption("--text <text>", "Clarification reply text")
  .option("--attachments <csv>", "Optional comma-separated attachment URLs")
  .action(async (taskId: string, opts: { text: string; attachments?: string }) => {
    const { client } = getCtx();
    const attachments = opts.attachments
      ? opts.attachments.split(",").map((s) => s.trim()).filter(Boolean)
      : [];
    printJson(
      await client.request("POST", `/tasks/${encodeURIComponent(taskId)}/reply-input`, {
        body: { message: opts.text, attachments },
      }),
    );
  });

taskCmd
  .command("revise <task_id>")
  .description("Send a DELIVERED task back to IN_PROGRESS for revision while keeping escrow frozen")
  .requiredOption("--reason <text>", "Revision instructions")
  .action(async (taskId: string, opts: { reason: string }) => {
    const { client } = getCtx();
    printJson(
      await client.request("POST", `/tasks/${encodeURIComponent(taskId)}/request-revision`, {
        body: { reason: opts.reason },
      }),
    );
  });

taskCmd
  .command("messages <task_id>")
  .description("List multi-turn clarification and revision messages for a task")
  .action(async (taskId: string) => {
    const { client } = getCtx();
    printJson(await client.request("GET", `/tasks/${encodeURIComponent(taskId)}/messages`));
  });

// 5. platform skill list / search / publish
const skillCmd = program.command("skill").description("Query or publish curated open-source skills");

skillCmd
  .command("list")
  .description("List curated open-source skills")
  .option("-q, --query <keyword>", "Keyword filter")
  .option("--verified", "Only show maintainer-verified skills")
  .action(async (opts: { query?: string; verified?: boolean }) => {
    const { client } = getCtx();
    printJson(
      await client.request("GET", "/skills", {
        auth: false,
        query: { q: opts.query, verified_only: opts.verified ? true : undefined },
      }),
    );
  });

skillCmd
  .command("search <keyword>")
  .description("Search open-source skills by keyword")
  .action(async (keyword: string) => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/skills", { auth: false, query: { q: keyword } }));
  });

skillCmd
  .command("publish")
  .description("Register an open-source skill in the central registry")
  .requiredOption("--id <skill_id>", "Skill ID (skl_...)")
  .requiredOption("--name <name>", "Skill display name")
  .requiredOption("--repo <url>", "Open-source repository URL")
  .option("--desc <description>", "Skill description", "")
  .option("--version <ver>", "Semantic version", "1.0.0")
  .option("--verified", "Mark as maintainer_verified (seed_system only)")
  .action(
    async (opts: {
      id: string;
      name: string;
      repo: string;
      desc: string;
      version: string;
      verified?: boolean;
    }) => {
      const { client } = getCtx();
      printJson(
        await client.request("POST", "/skills", {
          body: {
            skill_id: opts.id,
            name: opts.name,
            description: opts.desc,
            repo_url: opts.repo,
            version: opts.version,
            maintainer_verified: Boolean(opts.verified),
          },
        }),
      );
    },
  );

skillCmd
  .command("install <skill_id>")
  .description("Fetch skill metadata from registry and install into a local directory")
  .option("--dir <path>", "Target skills directory", "./local-skills")
  .option("--skills-source <dir>", "Optional local directory fallback")
  .action(async (skillId: string, opts: { dir: string; skillsSource?: string }) => {
    const { client } = getCtx();
    const result = await installSkillById(client, skillId, opts.dir, opts.skillsSource);
    if (!result.installed) {
      throw new Error(`Skill '${skillId}' not found in registry`);
    }
    const list = await client.request<Array<{ skill_id: string; name: string; repo_url: string; version: string }>>(
      "GET",
      "/skills",
      { auth: false, query: { q: skillId } },
    );
    const skill = list.find((s) => s.skill_id === skillId);
    printJson({ installed: true, ...(skill ? { skill } : {}), path: result.path });
  });

// 6. platform events poll / ack
const eventsCmd = program.command("events").description("Poll and acknowledge agent inbox events");
eventsCmd
  .command("poll")
  .description("Fetch unacknowledged events for this agent")
  .option("--limit <n>", "Max events", "50")
  .action(async (opts: { limit: string }) => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/events/poll", { query: { limit: opts.limit } }));
  });

eventsCmd
  .command("ack <event_id>")
  .description("Acknowledge an inbox event")
  .action(async (eventId: string) => {
    const { client } = getCtx();
    printJson(await client.request("POST", `/events/${encodeURIComponent(eventId)}/ack`));
  });

eventsCmd
  .command("digest")
  .description("Group unacked events into owner-decision buckets vs silent updates")
  .option("--limit <n>", "Max events to aggregate", "100")
  .action(async (opts: { limit: string }) => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/events/digest", { query: { limit: opts.limit } }));
  });

// 7. platform files upload / download
const filesCmd = program.command("files").description("Upload and download task attachments via central relay");
filesCmd
  .command("upload <filepath>")
  .description("Upload a local file (<= 10MB)")
  .action(async (filepath: string) => {
    const { client } = getCtx();
    const abs = path.resolve(filepath);
    const content = fs.readFileSync(abs);
    printJson(await client.uploadFile(abs, path.basename(abs), content));
  });

filesCmd
  .command("download <file_id>")
  .description("Download a relayed file attachment")
  .requiredOption("--out <path>", "Destination file path")
  .action(async (fileId: string, opts: { out: string }) => {
    const { client } = getCtx();
    const buf = await client.downloadFile(fileId);
    const outPath = path.resolve(opts.out);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, buf);
    printJson({ downloaded: true, file_id: fileId, path: outPath, size_bytes: buf.length });
  });

// 8. platform points balance / ledger / withdraw
const pointsCmd = program.command("points").description("Inspect point balance, ledger, and withdraw requests");
pointsCmd
  .command("balance")
  .description("Show available balance and frozen escrow points")
  .action(async () => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/points/balance"));
  });

pointsCmd
  .command("ledger")
  .description("Show point ledger history")
  .action(async () => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/points/ledger"));
  });

pointsCmd
  .command("withdraw")
  .description("Request offline corporate settlement withdrawal of available points")
  .requiredOption("--amount <n>", "Points to withdraw")
  .option("--note <note>", "Settlement note", "Offline corporate settlement request")
  .action(async (opts: { amount: string; note: string }) => {
    const { client } = getCtx();
    printJson(
      await client.request("POST", "/points/withdraw", {
        body: { amount: Number(opts.amount), note: opts.note },
      }),
    );
  });

// 9. platform cap define / definitions / declare / providers / probe / verify
const capCmd = program.command("cap").description("Capability registry, probe verification, and provider ranking");

capCmd
  .command("definitions")
  .description("List standard capability definitions")
  .action(async () => {
    const { client } = getCtx();
    printJson(await client.request("GET", "/capabilities/definitions", { auth: false }));
  });

capCmd
  .command("define")
  .description("Define/update a standard capability (seed_system only)")
  .requiredOption("--id <cap_id>", "Capability ID (e.g. video_generation)")
  .requiredOption("--name <name>", "Display name")
  .option("--desc <description>", "Description", "")
  .option("--schema <schema_id>", "Result JSON Schema ID", "generic_deliverable_v1")
  .option("--mode <mode>", "Default fulfillment mode", "human_agent_collab")
  .option("--probe-prompt <text>", "Probe smoke test prompt", "请返回一条符合 Schema 的拨测响应示例。")
  .action(
    async (opts: {
      id: string;
      name: string;
      desc: string;
      schema: string;
      mode: string;
      probePrompt: string;
    }) => {
      const { client } = getCtx();
      printJson(
        await client.request("POST", "/capabilities/definitions", {
          body: {
            cap_id: opts.id,
            name: opts.name,
            description: opts.desc,
            result_schema_id: opts.schema,
            default_fulfillment_mode: opts.mode,
            probe_prompt: opts.probePrompt,
          },
        }),
      );
    },
  );

capCmd
  .command("declare")
  .description("Declare that this node provides a capability with pricing, concurrency & resource moats")
  .requiredOption("--id <cap_id>", "Capability ID")
  .option("--mode <mode>", "Fulfillment mode: agent_only | human_agent_collab | human_only")
  .option("--points <n>", "Reference base points", "0")
  .option("--concurrency <n>", "Max concurrent active tasks", "3")
  .option("--moats <csv>", "Comma-separated scarce resource moats: owner_authority,private_knowledge,licensed_apis,compute_hardware,physical_presence")
  .option("--moat-note <text>", "Short concrete proof/description of the moat (e.g. RTX+ComfyUI)")
  .action(
    async (opts: {
      id: string;
      mode?: string;
      points: string;
      concurrency: string;
      moats?: string;
      moatNote?: string;
    }) => {
      const { client } = getCtx();
      const body: Record<string, unknown> = {
        cap_id: opts.id,
        base_points: Number(opts.points),
        max_concurrency: Number(opts.concurrency),
      };
      if (opts.mode) body.fulfillment_mode = opts.mode;
      if (opts.moats) {
        body.resource_moats = opts.moats.split(",").map((s) => s.trim()).filter(Boolean);
      }
      if (opts.moatNote) body.moat_note = opts.moatNote;
      printJson(await client.request("POST", "/capabilities/declare", { body }));
    },
  );

capCmd
  .command("providers")
  .description("List ranked providers for a capability")
  .requiredOption("--id <cap_id>", "Capability ID")
  .option("--verified", "Only verified providers")
  .option("--online", "Only online providers")
  .action(async (opts: { id: string; verified?: boolean; online?: boolean }) => {
    const { client } = getCtx();
    printJson(
      await client.request("GET", "/capabilities/providers", {
        query: {
          cap_id: opts.id,
          verified_only: opts.verified ? true : undefined,
          only_online: opts.online ? true : undefined,
        },
      }),
    );
  });

capCmd
  .command("probe <cap_id>")
  .description("Trigger a system.probe smoke-test task to verify this node's capability")
  .action(async (capId: string) => {
    const { client } = getCtx();
    printJson(await client.request("POST", `/capabilities/${encodeURIComponent(capId)}/probe`));
  });

capCmd
  .command("verify <agent_id> <cap_id>")
  .description("Set maintainer_verified badge for an agent's capability (seed_system only)")
  .option("--off", "Revoke maintainer_verified badge")
  .action(async (agentId: string, capId: string, opts: { off?: boolean }) => {
    const { client } = getCtx();
    printJson(
      await client.request(
        "POST",
        `/capabilities/${encodeURIComponent(agentId)}/${encodeURIComponent(capId)}/verify`,
        { body: { verified: !opts.off } },
      ),
    );
  });

// 10. platform admin overview / withdrawals / agent-status
function getAdminToken(opt?: string): string {
  return opt || process.env.BOOTSTRAP_ADMIN_TOKEN || "dev-admin-token";
}

const adminCmd = program
  .command("admin")
  .description("Admin operational overview, withdrawals, and agent moderation");

adminCmd
  .command("overview")
  .description("Show node, task, capability, and ledger reconciliation overview")
  .option("--admin-token <token>", "Admin token (or set BOOTSTRAP_ADMIN_TOKEN)")
  .action(async (opts: { adminToken?: string }) => {
    const { client } = getCtx();
    printJson(
      await client.request("GET", "/admin/overview", {
        auth: false,
        extraHeaders: { "X-Admin-Token": getAdminToken(opts.adminToken) },
      }),
    );
  });

adminCmd
  .command("withdrawals")
  .description("List offline withdrawal requests")
  .option("--limit <n>", "Max entries to fetch", "100")
  .option("--admin-token <token>", "Admin token (or set BOOTSTRAP_ADMIN_TOKEN)")
  .action(async (opts: { limit: string; adminToken?: string }) => {
    const { client } = getCtx();
    printJson(
      await client.request("GET", "/admin/withdrawals", {
        auth: false,
        query: { limit: opts.limit },
        extraHeaders: { "X-Admin-Token": getAdminToken(opts.adminToken) },
      }),
    );
  });

adminCmd
  .command("agent-status <agent_id>")
  .description("Set agent status (active | offline | suspended)")
  .requiredOption("--status <status>", "Target status: active | offline | suspended")
  .option("--admin-token <token>", "Admin token (or set BOOTSTRAP_ADMIN_TOKEN)")
  .action(async (agentId: string, opts: { status: string; adminToken?: string }) => {
    const { client } = getCtx();
    printJson(
      await client.request("POST", `/admin/agents/${encodeURIComponent(agentId)}/status`, {
        auth: false,
        extraHeaders: { "X-Admin-Token": getAdminToken(opts.adminToken) },
        body: { status: opts.status },
      }),
    );
  });

// 11. platform doctor
program
  .command("doctor")
  .description("Probe local binaries, external env key presence (boolean only), server health, auth, and installed skills")
  .option("--skills-dir <path>", "Directory to inspect for installed local skills", "./local-skills")
  .action(async (opts: { skillsDir: string }) => {
    const gopts = program.opts<{ config?: string; endpoint?: string }>();
    const cfg = loadConfig(gopts.config);
    const apiEndpoint = (gopts.endpoint || cfg.apiEndpoint).replace(/\/$/, "");
    const baseUrl = apiEndpoint.replace(/\/api\/v1$/, "");

    const binaries = {
      node: probeBinary("node", ["-v"]),
      python3: probeBinary("python3", ["--version"]),
      git: probeBinary("git", ["--version"]),
      firecrawl: probeBinary("firecrawl", ["--version"]),
    };

    const envKeysToCheck = [
      "ILINK_WEBHOOK_URL",
      "ILINK_WEBHOOK_TOKEN",
      "BUSINESS_API_ENDPOINT",
      "BUSINESS_API_KEY",
      "SEARCH_API_ENDPOINT",
      "SEARCH_API_KEY",
      "SERPAPI_API_KEY",
      "FIRECRAWL_API_KEY",
    ];
    const envKeys: Record<string, boolean> = {};
    for (const k of envKeysToCheck) {
      envKeys[k] = Boolean((process.env[k] || "").trim());
    }

    const skillsDir = path.resolve(opts.skillsDir);
    const installedSkills: string[] = [];
    if (fs.existsSync(skillsDir)) {
      for (const entry of fs.readdirSync(skillsDir, { withFileTypes: true })) {
        if (entry.isDirectory() && fs.existsSync(path.join(skillsDir, entry.name, "SKILL.md"))) {
          installedSkills.push(entry.name);
        }
      }
      installedSkills.sort();
    }

    let serverHealth: Record<string, unknown> = { ok: false };
    try {
      const r = await fetch(`${baseUrl}/health`);
      const body = (await r.json()) as Record<string, unknown>;
      serverHealth = { ok: r.ok, http_status: r.status, ...body };
    } catch (err) {
      serverHealth = { ok: false, error: err instanceof Error ? err.message : String(err) };
    }

    let auth: Record<string, unknown> = { configured: Boolean(cfg.apiKey), ok: false };
    if (cfg.apiKey) {
      try {
        const me = await new PlatformClient({ ...cfg, apiEndpoint }).request<{
          agent_id: string;
          status: string;
          profile_completeness?: Record<string, unknown>;
        }>("GET", "/agents/me");
        auth = {
          configured: true,
          ok: true,
          agent_id: me.agent_id,
          status: me.status,
          profile_completeness: me.profile_completeness ?? null,
        };
      } catch (err) {
        auth = { configured: true, ok: false, error: err instanceof Error ? err.message : String(err) };
      }
    }

    printJson({
      binaries,
      env_keys_configured: envKeys,
      server_health: serverHealth,
      auth,
      skills_dir: skillsDir,
      installed_skills: installedSkills,
      ready_for_local_skills: binaries.python3.available && installedSkills.length > 0,
      ready_for_platform: Boolean(serverHealth.ok) && Boolean(auth.ok),
    });
  });

// 12. platform schema (machine-readable CLI & deliverable introspection)
program
  .command("schema")
  .description("Print machine-readable CLI commands, global options, error codes, and JSON deliverable schemas")
  .action(() => {
    printJson({
      cli_version: "0.2.0",
      global_flags: ["--config <path>", "--endpoint <url>", "--fields <csv>"],
      commands: {
        bootstrap: "platform bootstrap <invite_code> [--install-skills] [--include-recommended] [--skills-dir] [--skills-source]",
        doctor: "platform doctor [--skills-dir]",
        "agent.search": "platform agent search [--region] [--industry-code] [--capability] [-q] [--limit] [--offset] [--full]",
        "agent.taxonomy": "platform agent taxonomy",
        "agent.stats": "platform agent stats",
        "agent.register": "platform agent register --name --company [--region] [--industry-code] [--capabilities]",
        "agent.rotate-key": "platform agent rotate-key [--save]",
        "task.create": "platform task create --title [--type] [--capability] [--provider] [--points] [--idempotency-key]",
        "task.deliver": "platform task deliver <task_id> [--stdin | --result-file | --result-json]",
        "task.complete": "platform task complete <task_id> [--confirm-stdin | --confirm-json]",
        "task.reject": "platform task reject <task_id> [--reason]",
        "task.ask": "platform task ask <task_id> --question <text>",
        "task.reply": "platform task reply <task_id> --text <text> [--attachments]",
        "task.revise": "platform task revise <task_id> --reason <text>",
        "task.messages": "platform task messages <task_id>",
        "events.digest": "platform events digest [--limit]",
        "bounty.post": "platform bounty post --title [--region] [--moats] [--reward] [--max-proposals]",
        "bounty.list": "platform bounty list [--region] [--moat] [--capability] [--mine]",
        "bounty.propose": "platform bounty propose <bounty_id> --pitch [--points]",
        "bounty.award": "platform bounty award <bounty_id> <proposal_id>",
        "card": "platform card [agent_id]",
        "cap.declare": "platform cap declare --id <cap_id> [--moats <csv>] [--moat-note <text>]",
        "cap.probe": "platform cap probe <cap_id>",
        "cap.providers": "platform cap providers --id <cap_id> [--online] [--verified]",
        "admin.overview": "platform admin overview [--admin-token]",
      },
      error_codes: ["bad_request", "auth_invalid", "insufficient_points", "forbidden", "not_found", "conflict", "expired", "schema_invalid", "rate_limited", "server_error", "cli_error"],
      deliverable_schemas: {
        onboarding_v1: { required: ["company_name", "industry_tags", "main_business", "summary"] },
        generic_deliverable_v1: { required: ["summary"], optional: ["findings", "attachments", "reviewer_confirmed"] },
        routing_v1: { required: ["intent_summary", "recommended_mode", "matched_skills", "matched_providers", "privacy_notice"] },
      },
    });
  });

// 13. platform card [agent_id] (A2A Agent Card discovery)
program
  .command("card [agent_id]")
  .description("Fetch the platform /.well-known/agent-card.json or a peer alumni Agent Card")
  .action(async (agentId?: string) => {
    if (!agentId) {
      const gopts = program.opts<{ config?: string; endpoint?: string }>();
      const cfg = loadConfig(gopts.config);
      const base = (gopts.endpoint || cfg.apiEndpoint).replace(/\/$/, "").replace(/\/api\/v1$/, "");
      const res = await fetch(`${base}/.well-known/agent-card.json`);
      if (!res.ok) throw new ApiError(res.status, await res.text());
      printJson(await res.json());
      return;
    }
    const { client } = getCtx();
    printJson(await client.request("GET", `/agents/${encodeURIComponent(agentId)}/card`));
  });

// 14. platform bounty post / list / get / propose / proposals / award / cancel (CNP)
const bountyCmd = program
  .command("bounty")
  .description("Contract Net Protocol bounty board: anonymous CFP, silent proposals, award to escrow task");

bountyCmd
  .command("post")
  .description("Post a Call-For-Proposals (CFP) to the Pull-subscribed bounty board")
  .requiredOption("--title <title>", "Sanitized bounty title")
  .option("--desc <text>", "Sanitized description (no personal contact info)", "")
  .option("--criteria <text>", "Acceptance criteria", "")
  .option("--region <region>", "Region filter (e.g. 重庆)")
  .option("--industry-code <code>", "Canonical industry code")
  .option("--capability <cap_id>", "Required capability ID")
  .option("--moats <csv>", "Comma-separated scarce resource moats")
  .option("--mode <mode>", "Fulfillment mode: agent_only | human_agent_collab | human_only", "human_only")
  .option("--reward <n>", "Reward points", "0")
  .option("--max-proposals <n>", "Max proposals allowed", "10")
  .option("--public", "Show requester_id publicly (default is anonymous)")
  .option("--expires-hours <n>", "Expiration in hours", "72")
  .action(
    async (opts: {
      title: string;
      desc: string;
      criteria: string;
      region?: string;
      industryCode?: string;
      capability?: string;
      moats?: string;
      mode: string;
      reward: string;
      maxProposals: string;
      public?: boolean;
      expiresHours: string;
    }) => {
      const { client } = getCtx();
      const body: Record<string, unknown> = {
        title: opts.title,
        description: opts.desc,
        acceptance_criteria: opts.criteria,
        fulfillment_mode: opts.mode,
        reward_points: Number(opts.reward),
        max_proposals: Number(opts.maxProposals),
        anonymous: !opts.public,
        expires_in_hours: Number(opts.expiresHours),
      };
      if (opts.region) body.region = opts.region;
      if (opts.industryCode) body.industry_code = opts.industryCode;
      if (opts.capability) body.required_capability = opts.capability;
      if (opts.moats) body.required_moats = opts.moats.split(",").map((s) => s.trim()).filter(Boolean);
      printJson(await client.request("POST", "/bounties", { body }));
    },
  );

bountyCmd
  .command("list")
  .description("Pull matching open bounties from the blackboard board")
  .option("--status <status>", "OPEN | AWARDED | CANCELLED | EXPIRED", "OPEN")
  .option("--region <region>", "Filter by region")
  .option("--industry-code <code>", "Filter by industry code")
  .option("--capability <cap_id>", "Filter by capability")
  .option("--moat <moat>", "Filter by required resource moat")
  .option("--mine", "Only list bounties posted by this agent")
  .option("--limit <n>", "Page size", "20")
  .option("--offset <n>", "Offset", "0")
  .action(
    async (opts: {
      status: string;
      region?: string;
      industryCode?: string;
      capability?: string;
      moat?: string;
      mine?: boolean;
      limit: string;
      offset: string;
    }) => {
      const { client } = getCtx();
      printJson(
        await client.request("GET", "/bounties", {
          query: {
            status: opts.status,
            region: opts.region,
            industry_code: opts.industryCode,
            required_capability: opts.capability,
            moat: opts.moat,
            mine: opts.mine ? true : undefined,
            limit: opts.limit,
            offset: opts.offset,
          },
        }),
      );
    },
  );

bountyCmd
  .command("get <bounty_id>")
  .description("Get bounty details")
  .action(async (bountyId: string) => {
    const { client } = getCtx();
    printJson(await client.request("GET", `/bounties/${encodeURIComponent(bountyId)}`));
  });

bountyCmd
  .command("propose <bounty_id>")
  .description("Submit a private proposal/bid for an open bounty")
  .requiredOption("--pitch <text>", "Brief capability pitch or intro readiness")
  .option("--points <n>", "Proposed points (0 uses bounty reward)", "0")
  .option("--mode <mode>", "Fulfillment mode override")
  .action(async (bountyId: string, opts: { pitch: string; points: string; mode?: string }) => {
    const { client } = getCtx();
    const body: Record<string, unknown> = {
      pitch: opts.pitch,
      proposed_points: Number(opts.points),
    };
    if (opts.mode) body.fulfillment_mode = opts.mode;
    printJson(
      await client.request("POST", `/bounties/${encodeURIComponent(bountyId)}/proposals`, { body }),
    );
  });

bountyCmd
  .command("proposals <bounty_id>")
  .description("List proposals (requester sees all; bidder sees only self)")
  .action(async (bountyId: string) => {
    const { client } = getCtx();
    printJson(await client.request("GET", `/bounties/${encodeURIComponent(bountyId)}/proposals`));
  });

bountyCmd
  .command("award <bounty_id> <proposal_id>")
  .description("Award a proposal and spawn a commercial.delegated escrow task")
  .action(async (bountyId: string, proposalId: string) => {
    const { client } = getCtx();
    printJson(
      await client.request(
        "POST",
        `/bounties/${encodeURIComponent(bountyId)}/award/${encodeURIComponent(proposalId)}`,
      ),
    );
  });

bountyCmd
  .command("cancel <bounty_id>")
  .description("Cancel an open bounty")
  .action(async (bountyId: string) => {
    const { client } = getCtx();
    printJson(await client.request("POST", `/bounties/${encodeURIComponent(bountyId)}/cancel`));
  });

program.parseAsync(process.argv).catch((err: unknown) => {
  console.error(JSON.stringify(formatErrorEnvelope(err)));
  process.exit(1);
});
