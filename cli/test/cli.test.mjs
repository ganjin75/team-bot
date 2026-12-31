import assert from "node:assert/strict";
import { execFile, execFileSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

const CLI = path.resolve("dist/index.js");

test("CLI help exposes all new commands", () => {
  const out = execFileSync("node", [CLI, "--help"], { encoding: "utf8" });
  for (const cmd of ["bootstrap", "invite", "agent", "task", "skill", "events", "files", "points", "cap", "admin", "doctor", "schema", "card", "bounty"]) {
    assert.match(out, new RegExp(`\\b${cmd}\\b`));
  }
  const taskHelpMore = execFileSync("node", [CLI, "task", "--help"], { encoding: "utf8" });
  for (const sub of ["ask", "reply", "revise", "messages"]) {
    assert.match(taskHelpMore, new RegExp(`\\b${sub}\\b`));
  }
  const bootHelp = execFileSync("node", [CLI, "bootstrap", "--help"], { encoding: "utf8" });
  assert.match(bootHelp, /--install-skills/);
  assert.match(bootHelp, /--include-recommended/);
  const agentHelp = execFileSync("node", [CLI, "agent", "--help"], { encoding: "utf8" });
  assert.match(agentHelp, /\brotate-key\b/);
  assert.match(agentHelp, /\bstats\b/);
  assert.match(agentHelp, /\bsearch\b/);
  assert.match(agentHelp, /\btaxonomy\b/);
  const adminHelp = execFileSync("node", [CLI, "admin", "--help"], { encoding: "utf8" });
  assert.match(adminHelp, /\boverview\b/);
  assert.match(adminHelp, /\bwithdrawals\b/);
  assert.match(adminHelp, /\bagent-status\b/);
  const taskHelp = execFileSync("node", [CLI, "task", "--help"], { encoding: "utf8" });
  assert.match(taskHelp, /\blist\b/);
  assert.match(taskHelp, /\breject\b/);
  const capHelp = execFileSync("node", [CLI, "cap", "--help"], { encoding: "utf8" });
  assert.match(capHelp, /\bprobe\b/);
  assert.match(capHelp, /\bdeclare\b/);
  const capDeclareHelp = execFileSync("node", [CLI, "cap", "declare", "--help"], { encoding: "utf8" });
  assert.match(capDeclareHelp, /--moats/);
  const eventsHelp = execFileSync("node", [CLI, "events", "--help"], { encoding: "utf8" });
  assert.match(eventsHelp, /\bdigest\b/);
  const ptsHelp = execFileSync("node", [CLI, "points", "--help"], { encoding: "utf8" });
  assert.match(ptsHelp, /\bwithdraw\b/);
});

test("CLI round-trips events, heartbeat, withdraw, and skill install against mock HTTP server", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "teambot-cli-test-"));
  const localSkillSrc = path.join(tmpDir, "src-skill");
  fs.mkdirSync(localSkillSrc, { recursive: true });
  fs.writeFileSync(path.join(localSkillSrc, "SKILL.md"), "# demo skill\n");

  const seen = [];
  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    let body = "";
    for await (const chunk of req) body += chunk;
    seen.push({
      method: req.method,
      path: url.pathname,
      search: url.search,
      idem: req.headers["idempotency-key"],
      adminToken: req.headers["x-admin-token"],
      body,
    });

    res.setHeader("Content-Type", "application/json");
    if (url.pathname === "/api/v1/agents/heartbeat") {
      res.end(JSON.stringify({ agent_id: "agt_1", status: "active" }));
    } else if (url.pathname === "/api/v1/agents/rotate-key" && req.method === "POST") {
      res.end(JSON.stringify({ agent: { agent_id: "agt_1" }, api_key: "ak_rotated_new" }));
    } else if (url.pathname === "/api/v1/admin/overview") {
      res.end(JSON.stringify({ ledger: { ledger_balanced: true } }));
    } else if (url.pathname === "/health") {
      res.end(JSON.stringify({ status: "ok", db: true, redis: true }));
    } else if (url.pathname === "/api/v1/agents/me") {
      res.end(JSON.stringify({ agent_id: "agt_1", status: "active" }));
    } else if (url.pathname === "/api/v1/tasks/tsk_402/complete") {
      res.statusCode = 402;
      res.end(JSON.stringify({ detail: "insufficient points" }));
    } else if (url.pathname === "/api/v1/tasks/tsk_stdin/deliver" && req.method === "POST") {
      res.end(JSON.stringify({ task_id: "tsk_stdin", status: "DELIVERED", echo: JSON.parse(body) }));
    } else if (url.pathname === "/api/v1/bootstrap/inv_boot") {
      res.end(
        JSON.stringify({
          agent_id: "agt_boot",
          agent_api_key: "ak_boot",
          role: "alumni",
          api_endpoint: `http://127.0.0.1:${port}/api/v1`,
          skills_repo_url: "https://example.com/skills",
          starter_skills: [
            { skill_id: "skl_demo", required: true },
            { skill_id: "skl_opt", required: false },
          ],
        }),
      );
    } else if (url.pathname === "/api/v1/events/poll") {
      res.end(JSON.stringify([{ event_id: "evt_1", event_type: "task.assigned" }]));
    } else if (url.pathname === "/api/v1/events/evt_1/ack") {
      res.end(JSON.stringify({ event_id: "evt_1", acked_at: "2026-12-29T00:00:00Z" }));
    } else if (url.pathname === "/api/v1/points/withdraw") {
      res.end(JSON.stringify({ agent_id: "agt_1", available_balance: 50, frozen_escrow: 0 }));
    } else if (url.pathname === "/api/v1/tasks" && req.method === "POST") {
      res.statusCode = 201;
      res.end(JSON.stringify({ task_id: "tsk_1" }));
    } else if (url.pathname === "/api/v1/skills") {
      res.end(
        JSON.stringify([
          { skill_id: "skl_demo", name: "Demo", repo_url: `file://${localSkillSrc}`, version: "1.0.0" },
        ]),
      );
    } else {
      res.statusCode = 404;
      res.end("{}");
    }
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const cfgPath = path.join(tmpDir, "cfg.json");
  fs.writeFileSync(
    cfgPath,
    JSON.stringify({ apiEndpoint: `http://127.0.0.1:${port}/api/v1`, agentId: "agt_1", apiKey: "ak_test" }),
  );

  try {
    const run = async (...args) => {
      const { stdout } = await execFileAsync("node", [CLI, "--config", cfgPath, ...args], { encoding: "utf8" });
      return JSON.parse(stdout);
    };

    assert.equal((await run("agent", "heartbeat")).status, "active");
    assert.equal((await run("events", "poll"))[0].event_id, "evt_1");
    assert.ok((await run("events", "ack", "evt_1")).acked_at);
    assert.equal((await run("points", "withdraw", "--amount", "50")).available_balance, 50);
    assert.equal(
      (await run("task", "create", "--title", "demo", "--idempotency-key", "idem-123")).task_id,
      "tsk_1",
    );
    const inst = await run("skill", "install", "skl_demo", "--dir", path.join(tmpDir, "installed"));
    assert.equal(inst.installed, true);
    assert.ok(fs.existsSync(path.join(tmpDir, "installed", "skl_demo", "SKILL.md")));

    const createReq = seen.find((s) => s.path === "/api/v1/tasks");
    assert.equal(createReq.idem, "idem-123");

    const rotated = await run("agent", "rotate-key", "--save");
    assert.equal(rotated.api_key, "ak_rotated_new");
    const savedCfg = JSON.parse(fs.readFileSync(cfgPath, "utf8"));
    assert.equal(savedCfg.apiKey, "ak_rotated_new");

    const ov = await run("admin", "overview", "--admin-token", "secret-tok");
    assert.equal(ov.ledger.ledger_balanced, true);
    const adminReq = seen.find((s) => s.path === "/api/v1/admin/overview");
    assert.equal(adminReq.adminToken, "secret-tok");

    const bootDir = path.join(tmpDir, "boot-skills");
    const bootCfg = path.join(tmpDir, "boot.json");
    const { stdout: bootOut } = await execFileAsync(
      "node",
      [CLI, "--config", bootCfg, "--endpoint", `http://127.0.0.1:${port}/api/v1`, "bootstrap", "inv_boot", "--install-skills", "--skills-dir", bootDir],
      { encoding: "utf8" },
    );
    const bootJson = JSON.parse(bootOut);
    assert.equal(bootJson.skills_install_report.length, 1);
    assert.equal(bootJson.skills_install_report[0].skill_id, "skl_demo");
    assert.equal(bootJson.skills_install_report[0].installed, true);
    assert.ok(fs.existsSync(path.join(bootDir, "skl_demo", "SKILL.md")));
    assert.ok(!fs.existsSync(path.join(bootDir, "skl_opt")));

    const { stdout: docOut } = await execFileAsync(
      "node",
      [CLI, "--config", cfgPath, "doctor", "--skills-dir", bootDir],
      { encoding: "utf8", env: { ...process.env, BUSINESS_API_KEY: "should-never-leak-xyz" } },
    );
    assert.ok(!docOut.includes("should-never-leak-xyz"));
    const doc = JSON.parse(docOut);
    assert.equal(doc.server_health.ok, true);
    assert.equal(doc.auth.ok, true);
    assert.equal(doc.env_keys_configured.BUSINESS_API_KEY, true);
    assert.deepEqual(doc.installed_skills, ["skl_demo"]);

    // platform schema introspection
    const schema = await run("schema");
    assert.ok(schema.deliverable_schemas.onboarding_v1);
    assert.ok(schema.error_codes.includes("insufficient_points"));

    // --fields projection
    const projected = await run("--fields", "agent_id", "agent", "me");
    assert.deepEqual(projected, { agent_id: "agt_1" });

    // --stdin JSON input avoids shell escaping
    const stdinDeliver = await new Promise((resolve, reject) => {
      const proc = execFile("node", [CLI, "--config", cfgPath, "task", "deliver", "tsk_stdin", "--stdin"], (e, so) => {
        if (e) reject(e);
        else {
          try {
            resolve(JSON.parse(so));
          } catch (pe) {
            reject(pe);
          }
        }
      });
      proc.stdin.end(JSON.stringify({ summary: "from stdin" }));
    });
    assert.equal(stdinDeliver.echo.result_payload.summary, "from stdin");

    // Structured JSON error envelope on HTTP 402 (strip Node experimental stderr warning line)
    const errOut = await new Promise((resolve, reject) => {
      execFile("node", [CLI, "--config", cfgPath, "task", "complete", "tsk_402"], (e, _so, se) => {
        try {
          assert.ok(e);
          const jsonLine = se.trim().split(/\r?\n/).reverse().find((l) => l.startsWith("{"));
          assert.ok(jsonLine, `Expected JSON error envelope in stderr, got: ${se}`);
          resolve(JSON.parse(jsonLine));
        } catch (pe) {
          reject(pe);
        }
      });
    });
    assert.equal(errOut.error.code, "insufficient_points");
    assert.equal(errOut.error.http_status, 402);
    assert.equal(errOut.error.retryable, false);
    assert.ok(errOut.error.next_action);
  } finally {
    server.closeAllConnections?.();
    server.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
