import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { execFile } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync } from 'node:fs';
import http from 'node:http';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const execFileAsync = promisify(execFile);

import {
  assertSameOrigin,
  derivePublicBase,
  parseArgs,
  parseJsonArg,
  safeResolveInside,
} from '../../skills/alumni-onboard/platform.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const PLATFORM_MJS = resolve(HERE, '../../skills/alumni-onboard/platform.mjs');

test('security helpers: safeResolveInside blocks traversal & absolute paths', () => {
  const root = '/tmp/team-bot-test-root';
  assert.equal(safeResolveInside(root, 'alumni-onboard/SKILL.md'), '/tmp/team-bot-test-root/alumni-onboard/SKILL.md');
  assert.throws(() => safeResolveInside(root, '../etc/passwd'), /escapes/i);
  assert.throws(() => safeResolveInside(root, 'a/../../escape'), /escapes/i);
  assert.throws(() => safeResolveInside(root, '/etc/passwd'), /Unsafe/i);
  assert.throws(() => safeResolveInside(root, 'bad\0path'), /Unsafe/i);
});

test('security helpers: assertSameOrigin blocks cross-origin update URLs', () => {
  assert.equal(
    assertSameOrigin('https://example.com/teambot/skills/a.mjs', 'https://example.com/teambot'),
    'https://example.com/teambot/skills/a.mjs',
  );
  assert.throws(
    () => assertSameOrigin('https://evil.example.net/payload.mjs', 'https://example.com/teambot'),
    /Cross-origin/i,
  );
  assert.equal(derivePublicBase('https://example.com/teambot/api/v1/'), 'https://example.com/teambot');
  assert.deepEqual(parseArgs(['join', '--referrer', 'agt_123', '--flag']), {
    pos: ['join'],
    opts: { referrer: 'agt_123', flag: true },
  });
  assert.throws(() => parseJsonArg('{bad', '--result-json'), /Invalid JSON/i);
});

test('platform.mjs CLI end-to-end: join, status, pull --ack-silent, and verified update', async () => {
  const home = mkdtempSync(join(tmpdir(), 'teambot-home-'));
  const skillBody = '# verified skill\n';
  const skillShaFull = crypto.createHash('sha256').update(skillBody).digest('hex');
  const seen = { joinBody: null, ackedIds: null, sinceParam: null };

  const server = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const raw = Buffer.concat(chunks).toString('utf8');
    const url = new URL(req.url, 'http://127.0.0.1');

    if (req.method === 'GET' && url.pathname === '/health') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'ok', version: '0.6.0', db: true, redis: true }));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/api/v1/bootstrap/open') {
      seen.joinBody = JSON.parse(raw || '{}');
      res.writeHead(201, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({
        invite_code: 'open',
        referrer_id: seen.joinBody.referrer_id || null,
        agent_id: 'agt_demo_001',
        agent_api_key: 'secret_key_never_print_me',
        role: 'alumni',
        api_endpoint: `http://127.0.0.1:${server.address().port}/api/v1`,
        skills_repo_url: `http://127.0.0.1:${server.address().port}/skills`,
      }));
      return;
    }
    if (req.method === 'GET' && url.pathname === '/api/v1/events/digest') {
      seen.sinceParam = url.searchParams.get('since');
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({
        platform_version: '0.6.0',
        skills_manifest_hash: 'abc123def456',
        total_unacked: 1,
        action_count: 0,
        silent_count: 1,
        event_ids: ['evt_1'],
        needs_owner_accept: [],
        needs_owner_input: [],
        needs_owner_review: [],
        needs_onboarding_confirm: [],
        needs_bounty_selection: [],
        silent_updates: [{ event_id: 'evt_1', event_type: 'task.completed', payload: {} }],
      }));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/api/v1/events/ack-batch') {
      seen.ackedIds = JSON.parse(raw).event_ids;
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ acked_count: seen.ackedIds.length, acked_event_ids: seen.ackedIds }));
      return;
    }
    if (req.method === 'GET' && url.pathname === '/skills/index.json') {
      const port = server.address().port;
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({
        platform_version: '0.6.0',
        skills_manifest_hash: 'abc123def456',
        skill_versions: { 'alumni-onboard': skillShaFull.slice(0, 12) },
        skills: {
          'alumni-onboard': [{
            path: 'alumni-onboard/SKILL.md',
            url: `http://127.0.0.1:${port}/skills/alumni-onboard/SKILL.md`,
            sha256: skillShaFull.slice(0, 12),
            sha256_full: skillShaFull,
            size: Buffer.byteLength(skillBody),
          }],
        },
      }));
      return;
    }
    if (req.method === 'GET' && url.pathname === '/skills/alumni-onboard/SKILL.md') {
      res.writeHead(200, { 'Content-Type': 'text/markdown' });
      res.end(skillBody);
      return;
    }
    res.writeHead(404);
    res.end('not found');
  });

  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const endpoint = `http://127.0.0.1:${server.address().port}/api/v1`;
  const env = { ...process.env, ALUMNI_PLATFORM_HOME: home };

  const runPlatform = async (...args) => {
    const { stdout } = await execFileAsync(process.execPath, [PLATFORM_MJS, ...args], { env, encoding: 'utf8' });
    return stdout;
  };

  try {
    // 1. join saves 0600 config and NEVER prints raw API key
    const joinOut = await runPlatform('join', '--endpoint', endpoint, '--referrer', 'agt_ref_1');
    assert.ok(!joinOut.includes('secret_key_never_print_me'), 'API key leaked to stdout!');
    const joinJson = JSON.parse(joinOut);
    assert.equal(joinJson.manifest.agent_api_key, '[SAVED_TO_CONFIG_600]');
    assert.equal(seen.joinBody.referrer_id, 'agt_ref_1');
    const cfgMode = statSync(join(home, 'config.json')).mode & 0o777;
    assert.equal(cfgMode, 0o600);

    // 2. status confirms health, config, and zero phantom wechat directory
    const statusJson = JSON.parse(await runPlatform('status'));
    assert.equal(statusJson.configured, true);
    assert.equal(statusJson.wechat_configured, false);
    assert.equal(statusJson.watch_running, false);
    assert.equal(statusJson.server_health.status, 'ok');
    assert.equal(existsSync(join(home, 'wechat-ilink')), false);

    // 3. pull --since ... --ack-silent works cleanly in on-demand mode
    const pullJson = JSON.parse(await runPlatform('pull', '--since', '2026-01-01T00:00:00Z', '--ack-silent'));
    assert.equal(pullJson.mode, 'on_demand_pull');
    assert.equal(seen.sinceParam, '2026-01-01T00:00:00Z');
    assert.deepEqual(seen.ackedIds, ['evt_1']);
    assert.deepEqual(pullJson.acked_silent_ids, ['evt_1']);

    // 4. update verifies full 64-char SHA-256 and writes file inside skills/
    const updJson = JSON.parse(await runPlatform('update', 'alumni-onboard'));
    assert.equal(updJson.ok, true);
    assert.equal(updJson.updated_count, 1);
    assert.equal(readFileSync(join(home, 'skills/alumni-onboard/SKILL.md'), 'utf8'), skillBody);
  } finally {
    server.close();
    rmSync(home, { recursive: true, force: true });
  }
});

test('platform.mjs update rejects tampered SHA-256 and traversal payloads', async () => {
  const home = mkdtempSync(join(tmpdir(), 'teambot-sec-'));
  let mode = 'tamper';
  const server = http.createServer((req, res) => {
    const port = server.address().port;
    if (req.url === '/skills/index.json') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      const entry =
        mode === 'tamper'
          ? { path: 'alumni-onboard/SKILL.md', url: `http://127.0.0.1:${port}/skills/a.md`, sha256_full: '0'.repeat(64) }
          : { path: '../../escaped.txt', url: `http://127.0.0.1:${port}/skills/a.md`, sha256_full: '0'.repeat(64) };
      res.end(JSON.stringify({
        platform_version: '0.6.0',
        skills_manifest_hash: 'bad',
        skill_versions: { 'alumni-onboard': 'bad' },
        skills: { 'alumni-onboard': [entry] },
      }));
      return;
    }
    res.writeHead(200, { 'Content-Type': 'text/plain' });
    res.end('tampered content');
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const endpoint = `http://127.0.0.1:${server.address().port}/api/v1`;
  const env = { ...process.env, ALUMNI_PLATFORM_HOME: home };

  try {
    await assert.rejects(
      () => execFileAsync(process.execPath, [PLATFORM_MJS, 'update', 'alumni-onboard', '--endpoint', endpoint], { env }),
      /SHA-256 mismatch/i,
    );
    assert.equal(existsSync(join(home, 'skills/alumni-onboard/SKILL.md')), false);

    mode = 'traversal';
    await assert.rejects(
      () => execFileAsync(process.execPath, [PLATFORM_MJS, 'update', 'alumni-onboard', '--endpoint', endpoint], { env }),
      /escapes/i,
    );
    assert.equal(existsSync(join(home, 'escaped.txt')), false);
  } finally {
    server.close();
    rmSync(home, { recursive: true, force: true });
  }
});
