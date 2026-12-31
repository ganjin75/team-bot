import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { execFile } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import http from 'node:http';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const execFileAsync = promisify(execFile);

import {
  assertSameOrigin,
  checkBundleAgainstContract,
  derivePublicBase,
  parseArgs,
  parseJsonArg,
  safeResolveInside,
  scanBundleDir,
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

test('multimodal bundle helpers: scanBundleDir & checkBundleAgainstContract', () => {
  const dir = mkdtempSync(join(tmpdir(), 'teambot-bundle-'));
  try {
    mkdirSync(join(dir, 'refs'), { recursive: true });
    mkdirSync(join(dir, 'video'), { recursive: true });
    mkdirSync(join(dir, 'audio'), { recursive: true });
    writeFileSync(join(dir, '.env'), 'SECRET=never_upload');
    writeFileSync(join(dir, 'refs/logo.png'), Buffer.from('fakepng'));
    writeFileSync(join(dir, 'video/demo.mp4'), Buffer.from('fakevideo'));
    writeFileSync(join(dir, 'audio/brief.m4a'), Buffer.from('fakeaudio'));
    writeFileSync(
      join(dir, 'TASK.md'),
      '# 海报任务\n## 目标与用途\n春季发布\n\n参考图：[logo](refs/logo.png)\n视频：[demo](video/demo.mp4)\n录音：[brief](audio/brief.m4a)\n',
    );

    const scan = scanBundleDir(dir, { entryDoc: 'TASK.md' });
    assert.equal(scan.ok, true);
    assert.equal(scan.file_count, 4);
    assert.deepEqual(scan.media_counts, { audio: 1, markdown: 1, image: 1, video: 1 });
    assert.ok(scan.warnings.some((w) => w.includes('.env')));

    const contract = {
      contract_version: 'tb-contract-v1',
      input_bundle: {
        entry_doc: 'TASK.md',
        required_sections: ['目标与用途'],
        required_files: [{ slot: 'reference_images', pattern: 'refs/*.png', media_types: ['image'], min_count: 1, max_count: 4 }],
      },
    };
    const pass = checkBundleAgainstContract(scan, contract);
    assert.equal(pass.passed, true);

    // Missing required section fails cleanly
    const fail = checkBundleAgainstContract(scan, {
      ...contract,
      input_bundle: { ...contract.input_bundle, required_sections: ['目标与用途', '预算上限'] },
    });
    assert.equal(fail.passed, false);
    assert.ok(fail.issues.some((i) => i.includes('预算上限')));

    // Broken relative link inside TASK.md is caught before upload
    writeFileSync(join(dir, 'TASK.md'), '# 任务\n[missing](refs/does-not-exist.png)\n');
    const broken = scanBundleDir(dir, { entryDoc: 'TASK.md' });
    assert.equal(broken.ok, false);
    assert.deepEqual(broken.broken_links, ['refs/does-not-exist.png']);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('platform.mjs multimodal CLI round-trip: cap-guide -> bundle-check -> task-invoke -> task-unpack -> task-deliver-dir', async () => {
  const home = mkdtempSync(join(tmpdir(), 'teambot-rt-home-'));
  const taskDir = mkdtempSync(join(tmpdir(), 'teambot-rt-in-'));
  const workDir = mkdtempSync(join(tmpdir(), 'teambot-rt-work-'));
  const outDir = mkdtempSync(join(tmpdir(), 'teambot-rt-out-'));
  const recvDir = mkdtempSync(join(tmpdir(), 'teambot-rt-recv-'));

  mkdirSync(join(taskDir, 'refs'), { recursive: true });
  writeFileSync(join(taskDir, 'TASK.md'), '# 生成海报\n## 目标\n推广图\n![ref](refs/ref.png)\n');
  writeFileSync(join(taskDir, 'refs/ref.png'), Buffer.from('PNG_BYTES_12345'));

  mkdirSync(join(outDir, 'outputs'), { recursive: true });
  writeFileSync(join(outDir, 'RESULT.md'), '# 交付完成\n![out](outputs/poster.png)\n');
  writeFileSync(join(outDir, 'outputs/poster.png'), Buffer.from('FINAL_POSTER_999'));

  const filesDb = new Map();
  let fileSeq = 0;
  let storedTask = null;

  const server = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const buf = Buffer.concat(chunks);
    const url = new URL(req.url, 'http://127.0.0.1');

    if (req.method === 'POST' && url.pathname === '/api/v1/bootstrap/open') {
      res.writeHead(201, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({
        invite_code: 'open',
        agent_id: 'agt_1',
        agent_api_key: 'tok_1',
        role: 'alumni',
        api_endpoint: `http://127.0.0.1:${server.address().port}/api/v1`,
        skills_repo_url: `http://127.0.0.1:${server.address().port}/skills`,
      }));
      return;
    }
    if (req.method === 'GET' && url.pathname === '/api/v1/capabilities/poster/guide') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({
        protocol: 'tb-contract-v1',
        capability: { cap_id: 'poster', name: 'Poster Gen' },
        providers: [{
          agent_id: 'agt_prov',
          base_points: 10,
          contract: {
            contract_version: 'tb-contract-v1',
            caller_guide_md: 'Provide TASK.md + refs/*.png',
            input_bundle: {
              entry_doc: 'TASK.md',
              required_sections: ['目标'],
              required_files: [{ slot: 'refs', pattern: 'refs/*.png', media_types: ['image'], min_count: 1 }],
            },
          },
        }],
      }));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/api/v1/files') {
      // Extract multipart file bytes between CRLFCRLF and trailing boundary
      const headerEnd = buf.indexOf('\r\n\r\n');
      const boundary = buf.subarray(0, buf.indexOf('\r\n')).toString('utf8');
      const bodyStart = headerEnd + 4;
      const bodyEnd = buf.indexOf(`\r\n${boundary}`, bodyStart);
      const payload = buf.subarray(bodyStart, bodyEnd);
      fileSeq += 1;
      const fid = `fil_${fileSeq}`;
      const sha = crypto.createHash('sha256').update(payload).digest('hex');
      filesDb.set(fid, payload);
      res.writeHead(201, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({
        file_id: fid,
        size_bytes: payload.length,
        sha256: sha,
        download_url: `http://127.0.0.1:${server.address().port}/api/v1/files/${fid}`,
      }));
      return;
    }
    if (req.method === 'GET' && url.pathname.startsWith('/api/v1/files/')) {
      const fid = url.pathname.split('/').pop();
      const payload = filesDb.get(fid);
      res.writeHead(payload ? 200 : 404, { 'Content-Type': 'application/octet-stream' });
      res.end(payload || 'not found');
      return;
    }
    if (req.method === 'POST' && url.pathname === '/api/v1/tasks') {
      const body = JSON.parse(buf.toString('utf8'));
      storedTask = { task_id: 'tsk_bundle_1', status: 'PENDING_ACCEPT', ...body, result_payload: {} };
      res.writeHead(201, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(storedTask));
      return;
    }
    if (req.method === 'GET' && url.pathname === '/api/v1/tasks/tsk_bundle_1') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(storedTask));
      return;
    }
    if (req.method === 'POST' && url.pathname === '/api/v1/tasks/tsk_bundle_1/deliver') {
      const body = JSON.parse(buf.toString('utf8'));
      storedTask = { ...storedTask, status: 'DELIVERED', result_payload: body.result_payload };
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(storedTask));
      return;
    }
    res.writeHead(404);
    res.end('not found');
  });

  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const endpoint = `http://127.0.0.1:${server.address().port}/api/v1`;
  const env = { ...process.env, ALUMNI_PLATFORM_HOME: home };
  const run = async (...args) => JSON.parse((await execFileAsync(process.execPath, [PLATFORM_MJS, ...args], { env, encoding: 'utf8' })).stdout);

  try {
    await run('join', '--endpoint', endpoint);
    const guide = await run('cap-guide', 'poster');
    assert.equal(guide.providers[0].agent_id, 'agt_prov');

    const check = await run('bundle-check', '--dir', taskDir, '--cap', 'poster');
    assert.equal(check.ready, true);

    const invoked = await run('task-invoke', '--dir', taskDir, '--cap', 'poster', '--title', '海报生成', '--points', '10');
    assert.equal(invoked.task_id, 'tsk_bundle_1');
    assert.equal(invoked.context_payload.context_bundle.files.length, 2);

    const unpackedIn = await run('task-unpack', 'tsk_bundle_1', '--out', workDir);
    assert.equal(unpackedIn.file_count, 2);
    assert.equal(readFileSync(join(workDir, 'refs/ref.png'), 'utf8'), 'PNG_BYTES_12345');

    const delivered = await run('task-deliver-dir', 'tsk_bundle_1', '--dir', outDir, '--reviewer-confirmed');
    assert.equal(delivered.status, 'DELIVERED');

    const unpackedOut = await run('task-unpack', 'tsk_bundle_1', '--part', 'result', '--out', recvDir);
    assert.equal(unpackedOut.entry_doc, 'RESULT.md');
    assert.equal(readFileSync(join(recvDir, 'outputs/poster.png'), 'utf8'), 'FINAL_POSTER_999');
  } finally {
    server.close();
    for (const d of [home, taskDir, workDir, outDir, recvDir]) rmSync(d, { recursive: true, force: true });
  }
});
