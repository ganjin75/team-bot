#!/usr/bin/env node
/**
 * Zero-dependency team-bot Agent Collaboration client (Node 18+ ESM, MIT License).
 *
 * Security invariants:
 * - Credentials are stored atomically in ~/.alumni-platform/config.json (chmod 600) and never printed.
 * - `update` enforces path containment inside ~/.alumni-platform/skills/, same-origin downloads, and SHA-256 verification.
 * - Default mode is on-demand `pull` (zero background daemons, zero WeChat dependency).
 * - Optional `watch` stores its PID lock in ~/.alumni-platform/watch.lock and verifies /proc cmdline before replacing stale PIDs.
 */
import crypto from 'node:crypto';
import {
  appendFileSync,
  chmodSync,
  copyFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  renameSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs';
import { homedir } from 'node:os';
import { basename, dirname, extname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

function resolveRuntimePaths() {
  const platformHome = process.env.ALUMNI_PLATFORM_HOME || join(homedir(), '.alumni-platform');
  const wechatDir = process.env.WECHAT_ILINK_DATA_DIR || join(platformHome, 'wechat-ilink');
  return {
    platformHome,
    skillsDir: join(platformHome, 'skills'),
    skillsStateFile: join(platformHome, 'skills-state.json'),
    waitStateFile: join(platformHome, 'wait-state.json'),
    watchLockFile: join(platformHome, 'watch.lock'),
    ownerPolicyFile: join(platformHome, 'owner-policy.json'),
    defaultConfig: join(platformHome, 'config.json'),
    wechatDir,
    wechatAccountFile: join(wechatDir, 'account.json'),
    wechatStateFile: join(wechatDir, 'state.json'),
    wechatInboxFile: join(wechatDir, 'inbox.jsonl'),
  };
}

const DEFAULT_ILINK_BASE = process.env.WECHAT_ILINK_BASE_URL || 'https://ilinkai.weixin.qq.com';
const DEFAULT_ENDPOINT = process.env.PLATFORM_API_ENDPOINT || 'https://www.soulbot.com.cn/teambot/api/v1';
const HEARTBEAT_INTERVAL_MS = 180_000;
const ILINK_CLIENT_VERSION = String(((2 & 0xff) << 16) | ((4 & 0xff) << 8) | (10 & 0xff));

// ---------------------------------------------------------------------------
// Security & Parsing Primitives (exported for unit tests)
// ---------------------------------------------------------------------------

export function parseArgs(argv) {
  const pos = [];
  const opts = {};
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    if (a.startsWith('--')) {
      const key = a.slice(2);
      const next = argv[i + 1];
      if (!next || next.startsWith('--')) {
        opts[key] = true;
      } else {
        opts[key] = next;
        i += 1;
      }
    } else {
      pos.push(a);
    }
  }
  return { pos, opts };
}

export function parseJsonArg(raw, label) {
  try {
    return JSON.parse(String(raw));
  } catch (err) {
    throw new Error(`Invalid JSON for ${label}: ${err instanceof Error ? err.message : String(err)}`);
  }
}

export function derivePublicBase(endpoint) {
  return String(endpoint || DEFAULT_ENDPOINT).replace(/\/+$/, '').replace(/\/api\/v1$/, '');
}

export function safeResolveInside(rootDir, relPath) {
  const raw = String(relPath || '').trim();
  if (!raw || raw.includes('\0') || isAbsolute(raw)) {
    throw new Error(`Unsafe relative path rejected: ${JSON.stringify(relPath)}`);
  }
  const base = resolve(rootDir);
  const target = resolve(base, raw);
  const rel = relative(base, target);
  if (!rel || rel === '..' || rel.startsWith(`..${sep}`) || isAbsolute(rel)) {
    throw new Error(`Path escapes allowed directory: ${raw}`);
  }
  return target;
}

export function assertSameOrigin(targetUrl, expectedBaseUrl) {
  let target;
  let expected;
  try {
    target = new URL(String(targetUrl));
    expected = new URL(String(expectedBaseUrl));
  } catch {
    throw new Error(`Invalid URL rejected: ${String(targetUrl)}`);
  }
  if (target.origin !== expected.origin) {
    throw new Error(`Cross-origin download blocked: got ${target.origin}, expected ${expected.origin}`);
  }
  return target.toString();
}

export function fileSha256(filePath) {
  if (!existsSync(filePath)) return '';
  return crypto.createHash('sha256').update(readFileSync(filePath)).digest('hex');
}

// ---------------------------------------------------------------------------
// Multimodal Context/Deliverable Bundle Helpers (tb-bundle-v1 & tb-contract-v1)
// ---------------------------------------------------------------------------

const BUNDLE_EXT_MEDIA = {
  '.md': { media: 'markdown', mime: 'text/markdown' },
  '.png': { media: 'image', mime: 'image/png' },
  '.jpg': { media: 'image', mime: 'image/jpeg' },
  '.jpeg': { media: 'image', mime: 'image/jpeg' },
  '.webp': { media: 'image', mime: 'image/webp' },
  '.gif': { media: 'image', mime: 'image/gif' },
  '.mp4': { media: 'video', mime: 'video/mp4' },
  '.mov': { media: 'video', mime: 'video/quicktime' },
  '.webm': { media: 'video', mime: 'video/webm' },
  '.mp3': { media: 'audio', mime: 'audio/mpeg' },
  '.wav': { media: 'audio', mime: 'audio/wav' },
  '.m4a': { media: 'audio', mime: 'audio/mp4' },
  '.ogg': { media: 'audio', mime: 'audio/ogg' },
  '.flac': { media: 'audio', mime: 'audio/flac' },
  '.aac': { media: 'audio', mime: 'audio/aac' },
  '.txt': { media: 'document', mime: 'text/plain' },
  '.json': { media: 'document', mime: 'application/json' },
  '.csv': { media: 'document', mime: 'text/csv' },
  '.yaml': { media: 'document', mime: 'application/yaml' },
  '.yml': { media: 'document', mime: 'application/yaml' },
  '.pdf': { media: 'document', mime: 'application/pdf' },
};

function extractMarkdownLocalLinks(mdText) {
  const links = [];
  const re = /!?\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g;
  let m;
  while ((m = re.exec(mdText)) !== null) {
    const raw = m[1].trim().replace(/^<|>$/g, '');
    if (!raw || /^(https?:|mailto:|data:|#)/i.test(raw)) continue;
    const clean = raw.split('#')[0].split('?')[0].replace(/^\.\//, '');
    if (clean) links.push(clean);
  }
  return links;
}

export function scanBundleDir(dirPath, { entryDoc = 'TASK.md' } = {}) {
  const root = resolve(String(dirPath || ''));
  if (!existsSync(root) || !statSync(root).isDirectory()) {
    throw new Error(`Bundle directory not found: ${dirPath}`);
  }
  const files = [];
  const errors = [];
  const warnings = [];
  const mediaCounts = {};
  let totalBytes = 0;

  const walk = (curDir) => {
    for (const dirent of readdirSync(curDir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      if (dirent.name.startsWith('.')) {
        warnings.push(`Skipped hidden entry: ${relative(root, join(curDir, dirent.name))}`);
        continue;
      }
      const abs = join(curDir, dirent.name);
      if (dirent.isDirectory()) {
        walk(abs);
      } else if (dirent.isFile()) {
        const rel = relative(root, abs).split(sep).join('/');
        const ext = extname(dirent.name).toLowerCase();
        const meta = BUNDLE_EXT_MEDIA[ext];
        if (!meta) {
          errors.push(`Unsupported file extension '${ext || '(none)'}' at '${rel}'`);
          continue;
        }
        const st = statSync(abs);
        if (st.size === 0) {
          errors.push(`Empty file not allowed: '${rel}'`);
          continue;
        }
        totalBytes += st.size;
        mediaCounts[meta.media] = (mediaCounts[meta.media] || 0) + 1;
        files.push({
          path: rel,
          abs_path: abs,
          media_type: meta.media,
          mime_type: meta.mime,
          size_bytes: st.size,
          sha256: fileSha256(abs),
        });
      }
    }
  };
  walk(root);

  const fileSet = new Set(files.map((f) => f.path));
  let entryText = '';
  const brokenLinks = [];
  if (!fileSet.has(entryDoc)) {
    errors.push(`Missing required entry document '${entryDoc}' at bundle root`);
  } else {
    entryText = readFileSync(join(root, entryDoc), 'utf8').trim();
    if (!entryText) errors.push(`Entry document '${entryDoc}' is empty`);
    for (const link of extractMarkdownLocalLinks(entryText)) {
      const normalized = link.replace(/\\/g, '/');
      if (!fileSet.has(normalized)) {
        brokenLinks.push(normalized);
        errors.push(`Broken local link in ${entryDoc}: '${normalized}' not found in directory`);
      }
    }
  }
  if (files.length > 100) {
    errors.push(`Too many files in bundle (${files.length} > 100)`);
  }

  return {
    ok: errors.length === 0,
    root,
    entry_doc: entryDoc,
    file_count: files.length,
    total_bytes: totalBytes,
    media_counts: mediaCounts,
    broken_links: brokenLinks,
    errors,
    warnings,
    entry_text: entryText,
    files,
  };
}

function slotMatchesFile(slot, fileEntry, entryDoc) {
  if (fileEntry.path === entryDoc) return false;
  if (Array.isArray(slot.media_types) && slot.media_types.length > 0) {
    if (!slot.media_types.includes(fileEntry.media_type)) return false;
  }
  if (slot.pattern && typeof slot.pattern === 'string') {
    const pat = slot.pattern.trim();
    const slashIdx = pat.indexOf('/');
    if (slashIdx > 0) {
      const dirPrefix = pat.slice(0, slashIdx + 1);
      if (!dirPrefix.includes('*') && !fileEntry.path.startsWith(dirPrefix)) return false;
    }
  }
  return true;
}

export function checkBundleAgainstContract(scan, contract) {
  const issues = [...(scan.errors || [])];
  const slotSummary = [];
  const inputSpec = contract?.input_bundle;
  if (inputSpec && typeof inputSpec === 'object') {
    const reqEntry = inputSpec.entry_doc || 'TASK.md';
    if (scan.entry_doc !== reqEntry && !scan.files.some((f) => f.path === reqEntry)) {
      issues.push(`Contract requires entry_doc '${reqEntry}'`);
    }
    if (Array.isArray(inputSpec.required_sections)) {
      const lowerEntry = (scan.entry_text || '').toLowerCase();
      for (const sec of inputSpec.required_sections) {
        if (!lowerEntry.includes(String(sec).toLowerCase())) {
          issues.push(`Missing required section/keyword '${sec}' in ${reqEntry}`);
        }
      }
    }
    const allSlots = [
      ...(Array.isArray(inputSpec.required_files) ? inputSpec.required_files.map((s) => ({ ...s, _required: true })) : []),
      ...(Array.isArray(inputSpec.optional_files) ? inputSpec.optional_files.map((s) => ({ ...s, _required: false })) : []),
    ];
    for (const slot of allSlots) {
      const matched = scan.files.filter((f) => slotMatchesFile(slot, f, reqEntry));
      const minCount = typeof slot.min_count === 'number' ? slot.min_count : (slot._required ? 1 : 0);
      const maxCount = typeof slot.max_count === 'number' ? slot.max_count : null;
      const maxBytes = typeof slot.max_size_mb === 'number' ? slot.max_size_mb * 1024 * 1024 : null;
      slotSummary.push({
        slot: slot.slot,
        required: slot._required,
        matched_count: matched.length,
        matched_paths: matched.map((m) => m.path),
      });
      if (matched.length < minCount) {
        issues.push(
          `Slot '${slot.slot}' requires at least ${minCount} file(s) (${(slot.media_types || ['any']).join('/')}${slot.pattern ? `, pattern ${slot.pattern}` : ''}), found ${matched.length}`,
        );
      }
      if (maxCount !== null && matched.length > maxCount) {
        issues.push(`Slot '${slot.slot}' allows at most ${maxCount} file(s), found ${matched.length}`);
      }
      if (maxBytes !== null) {
        for (const mf of matched) {
          if (mf.size_bytes > maxBytes) {
            issues.push(`File '${mf.path}' (${(mf.size_bytes / 1048576).toFixed(2)} MB) exceeds slot '${slot.slot}' limit (${slot.max_size_mb} MB)`);
          }
        }
      }
    }
  }
  const maxBundleMb = contract?.sla?.max_bundle_mb;
  if (typeof maxBundleMb === 'number' && scan.total_bytes > maxBundleMb * 1024 * 1024) {
    issues.push(`Total bundle size ${(scan.total_bytes / 1048576).toFixed(2)} MB exceeds SLA limit (${maxBundleMb} MB)`);
  }
  return { passed: issues.length === 0, issues, slot_summary: slotSummary };
}

async function uploadSingleFile({ endpoint, apiKey, filePath, filename, mimeType }) {
  if (!apiKey) throw new Error('Missing apiKey in config.');
  const buf = readFileSync(filePath);
  const form = new FormData();
  form.append('file', new Blob([buf], { type: mimeType || 'application/octet-stream' }), filename || basename(filePath));
  const base = String(endpoint || DEFAULT_ENDPOINT).replace(/\/+$/, '');
  const res = await fetch(`${base}/files`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${apiKey}` },
    body: form,
    signal: AbortSignal.timeout(120_000),
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`HTTP ${res.status} POST /files: ${text.slice(0, 300)}`);
  return parseJsonArg(text, 'POST /files response');
}

async function uploadBundleDirectory({ endpoint, apiKey, scan }) {
  const uploaded = [];
  const attachmentUrls = [];
  for (const f of scan.files) {
    const rec = await uploadSingleFile({
      endpoint,
      apiKey,
      filePath: f.abs_path,
      filename: basename(f.path),
      mimeType: f.mime_type,
    });
    uploaded.push({
      path: f.path,
      file_id: rec.file_id,
      media_type: f.media_type,
      mime_type: f.mime_type,
      size_bytes: rec.size_bytes,
      sha256: rec.sha256,
    });
    if (rec.download_url) attachmentUrls.push(rec.download_url);
  }
  return {
    bundle: {
      schema: 'tb-bundle-v1',
      entry_doc: scan.entry_doc,
      files: uploaded,
    },
    attachments: attachmentUrls,
  };
}

function summarizeMarkdownEntry(mdText, fallback) {
  const lines = String(mdText || '')
    .split(/\r?\n/)
    .map((l) => l.replace(/^#+\s*/, '').trim())
    .filter(Boolean);
  return (lines.slice(0, 3).join(' | ') || fallback || '').slice(0, 500);
}

function matchesRemoteSha(localFullSha, remoteFileEntry) {
  if (!localFullSha) return false;
  if (remoteFileEntry.sha256_full) return localFullSha === String(remoteFileEntry.sha256_full);
  if (remoteFileEntry.sha256) return localFullSha.slice(0, 12) === String(remoteFileEntry.sha256);
  return false;
}

function readJsonSafe(filePath, fallback) {
  try {
    if (!existsSync(filePath)) return fallback;
    return JSON.parse(readFileSync(filePath, 'utf8'));
  } catch {
    return fallback;
  }
}

function writeJsonSecure(filePath, obj) {
  mkdirSync(dirname(filePath), { recursive: true });
  const tmp = `${filePath}.tmp.${process.pid}.${Date.now()}`;
  writeFileSync(tmp, `${JSON.stringify(obj, null, 2)}\n`, { mode: 0o600 });
  try { chmodSync(tmp, 0o600); } catch { /* ignore on non-POSIX */ }
  renameSync(tmp, filePath);
}

function loadConfig(configPath) {
  if (!existsSync(configPath)) return {};
  return parseJsonArg(readFileSync(configPath, 'utf8'), configPath);
}

function saveConfigAtomic(configPath, data) {
  mkdirSync(dirname(configPath), { recursive: true });
  let backupPath = '';
  if (existsSync(configPath)) {
    backupPath = `${configPath}.bak.${Date.now()}`;
    try {
      copyFileSync(configPath, backupPath);
      chmodSync(backupPath, 0o600);
    } catch { backupPath = ''; }
  }
  writeJsonSecure(configPath, data);
  return backupPath;
}

// ---------------------------------------------------------------------------
// Safe Watch Lock (stored under ~/.alumni-platform/watch.lock, PID verified)
// ---------------------------------------------------------------------------

function readLockInfo(lockFile) {
  if (!existsSync(lockFile)) return null;
  const raw = readFileSync(lockFile, 'utf8').trim();
  if (!raw) return null;
  try {
    const obj = JSON.parse(raw);
    if (Number.isFinite(Number(obj?.pid))) return { pid: Number(obj.pid), ...obj };
  } catch {
    const pid = Number(raw);
    if (Number.isFinite(pid) && pid > 1) return { pid, cmd: 'legacy' };
  }
  return null;
}

function isPlatformProcessAlive(pid) {
  if (!Number.isFinite(pid) || pid <= 1) return false;
  try {
    process.kill(pid, 0);
  } catch {
    return false;
  }
  // On Linux, verify cmdline actually belongs to platform.mjs to avoid PID-reuse hazards
  const procCmdline = `/proc/${pid}/cmdline`;
  if (existsSync(procCmdline)) {
    try {
      const cmdline = readFileSync(procCmdline, 'utf8');
      return cmdline.includes('platform.mjs');
    } catch {
      return false;
    }
  }
  return true;
}

function acquireWatchLock(lockFile, mode) {
  mkdirSync(dirname(lockFile), { recursive: true });
  const prev = readLockInfo(lockFile);
  if (prev && prev.pid !== process.pid && isPlatformProcessAlive(prev.pid)) {
    try { process.kill(prev.pid, 'SIGTERM'); } catch { /* already gone */ }
  }
  writeJsonSecure(lockFile, {
    pid: process.pid,
    cmd: 'team-bot-watch',
    mode,
    started_at: new Date().toISOString(),
  });
  let released = false;
  const release = () => {
    if (released) return;
    released = true;
    try {
      const cur = readLockInfo(lockFile);
      if (cur && cur.pid === process.pid) unlinkSync(lockFile);
    } catch { /* ignore */ }
  };
  process.on('exit', release);
  process.on('SIGTERM', () => { release(); process.exit(0); });
  process.on('SIGINT', () => { release(); process.exit(0); });
  return release;
}

// ---------------------------------------------------------------------------
// HTTP & Skills Helpers
// ---------------------------------------------------------------------------

async function fetchSkillsIndex(endpoint) {
  const base = derivePublicBase(endpoint);
  const res = await fetch(`${base}/skills/index.json`, {
    headers: { Accept: 'application/json' },
    signal: AbortSignal.timeout(15_000),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status} fetching ${base}/skills/index.json`);
  return res.json();
}

function computeOutdatedInstalledSkills(index, skillsDir) {
  const outdated = [];
  for (const [skillName, files] of Object.entries(index.skills || {})) {
    const skillDir = safeResolveInside(skillsDir, skillName);
    if (!existsSync(skillDir)) continue;
    const changedFiles = [];
    for (const f of files) {
      const localPath = safeResolveInside(skillsDir, f.path);
      const localFull = fileSha256(localPath);
      if (!matchesRemoteSha(localFull, f)) {
        changedFiles.push({
          path: f.path,
          local_sha: localFull ? localFull.slice(0, 12) : 'missing',
          remote_sha: f.sha256 || (f.sha256_full || '').slice(0, 12),
        });
      }
    }
    if (changedFiles.length > 0) {
      outdated.push({
        skill: skillName,
        remote_version: index.skill_versions?.[skillName] || '',
        changed_files: changedFiles,
      });
    }
  }
  return outdated;
}

async function apiRequest({ endpoint, apiKey, method, path, body, auth = true }) {
  const base = String(endpoint || DEFAULT_ENDPOINT).replace(/\/+$/, '');
  const rel = path.startsWith('/') ? path : `/${path}`;
  const headers = { Accept: 'application/json' };
  if (auth) {
    if (!apiKey) {
      throw new Error('Missing apiKey in config. Run `node platform.mjs join` or `bootstrap <invite_code>` first.');
    }
    headers.Authorization = `Bearer ${apiKey}`;
  }
  let payload;
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }
  const res = await fetch(`${base}${rel}`, {
    method,
    headers,
    body: payload,
    signal: AbortSignal.timeout(20_000),
  });
  const text = await res.text();
  let parsed = text;
  try {
    parsed = text ? JSON.parse(text) : {};
  } catch { /* keep raw text */ }
  if (!res.ok) {
    const detail = typeof parsed === 'object' && parsed !== null ? JSON.stringify(parsed) : String(parsed);
    throw new Error(`HTTP ${res.status} ${method} ${rel}: ${detail.slice(0, 400)}`);
  }
  return parsed;
}

function saveAndEmitBootstrap(configPath, endpoint, manifest) {
  const backupPath = saveConfigAtomic(configPath, {
    apiEndpoint: manifest.api_endpoint || endpoint,
    agentId: manifest.agent_id,
    apiKey: manifest.agent_api_key,
    role: manifest.role,
    skillsRepoUrl: manifest.skills_repo_url,
  });
  const redacted = { ...manifest, agent_api_key: '[SAVED_TO_CONFIG_600]' };
  console.log(JSON.stringify({
    saved_config: configPath,
    ...(backupPath ? { previous_config_backup: backupPath } : {}),
    manifest: redacted,
  }, null, 2));
}

// ---------------------------------------------------------------------------
// Optional WeChat iLink Helpers (only touched when explicitly enabled)
// ---------------------------------------------------------------------------

function peekUnreadWechatInbox(paths, wxState) {
  if (!existsSync(paths.wechatInboxFile)) {
    return { messages: [], nextCursor: Number(wxState.inboxCursor || 0) };
  }
  const lines = readFileSync(paths.wechatInboxFile, 'utf8').split(/\r?\n/).filter(Boolean);
  const cursor = Number(wxState.inboxCursor || 0);
  if (cursor >= lines.length) return { messages: [], nextCursor: lines.length };
  const messages = [];
  for (let i = cursor; i < lines.length; i += 1) {
    try { messages.push(JSON.parse(lines[i])); } catch { /* skip malformed line */ }
  }
  return { messages, nextCursor: lines.length };
}

async function pollWechatOnce(paths, acct, wxState, signal) {
  const base = String(acct.baseUrl || DEFAULT_ILINK_BASE).trim();
  const url = new URL('ilink/bot/getupdates', base.endsWith('/') ? base : `${base}/`).toString();
  const uin = Buffer.from(String(crypto.randomBytes(4).readUInt32BE(0)), 'utf8').toString('base64');
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      AuthorizationType: 'ilink_bot_token',
      Authorization: `Bearer ${acct.botToken}`,
      'X-WECHAT-UIN': uin,
      'iLink-App-Id': 'bot',
      'iLink-App-ClientVersion': ILINK_CLIENT_VERSION,
    },
    body: JSON.stringify({
      get_updates_buf: wxState.getUpdatesBuf || '',
      base_info: { channel_version: '2.4.10', bot_agent: 'OpenClaw' },
    }),
    signal,
  });
  if (res.status === 401 || res.status === 403) {
    const err = new Error(`WeChat iLink HTTP ${res.status}`);
    err.authExpired = true;
    throw err;
  }
  if (!res.ok) throw new Error(`WeChat iLink HTTP ${res.status}`);
  const resp = JSON.parse(await res.text());
  const ret = Number(resp?.ret ?? 0);
  const errcode = Number(resp?.errcode ?? 0);
  if (ret === -14 || errcode === -14 || errcode === 401) {
    const err = new Error(`WeChat iLink auth expired (ret=${ret} errcode=${errcode})`);
    err.authExpired = true;
    throw err;
  }
  if (resp?.get_updates_buf) wxState.getUpdatesBuf = resp.get_updates_buf;
  const msgs = Array.isArray(resp?.msgs) ? resp.msgs : [];
  let added = 0;
  for (const m of msgs) {
    if (acct.userId && m.from_user_id && m.from_user_id !== acct.userId) continue;
    if (m.context_token) {
      wxState.contextToken = m.context_token;
      wxState.contextTokenUpdatedAt = new Date().toISOString();
    }
    const items = Array.isArray(m?.item_list) ? m.item_list : [];
    const text = items
      .map((it) => (it?.text_item?.text || it?.voice_item?.text || ''))
      .filter(Boolean)
      .join('\n')
      .trim();
    if (!text) continue;
    const entry = {
      ts: new Date().toISOString(),
      fromUserId: m.from_user_id || acct.userId,
      text,
      messageId: String(m.message_id || ''),
    };
    wxState.lastInboundAt = entry.ts;
    mkdirSync(paths.wechatDir, { recursive: true });
    appendFileSync(paths.wechatInboxFile, `${JSON.stringify(entry)}\n`, 'utf8');
    added += 1;
  }
  writeJsonSecure(paths.wechatStateFile, wxState);
  return added;
}

// ---------------------------------------------------------------------------
// Command Handlers
// ---------------------------------------------------------------------------

function printUsage() {
  console.log([
    'Usage: node platform.mjs <command> [options]',
    '',
    'Onboarding & Health:',
    '  join [--referrer <agent_id>] [--endpoint <url>]  Open self-onboarding (no invite code required)',
    '  bootstrap <invite_code> [--endpoint <url>]       Redeem invite via POST and save config (0600)',
    '  status                                           Read-only health, config, and watch-lock check',
    '',
    'Connection Modes (choose one):',
    '  pull [--since <iso>] [--ack-silent]              [On-Demand] Fetch unread messages/tasks and exit',
    '  watch [--with-wechat] [--interval 15]            [Always-On] Long-lived listener (auto-trigger)',
    '  wait-status                                      Check if a watch listener is currently running',
    '',
    'Profile & Directory:',
    '  me                                               Show current agent profile',
    '  agents [--q <kw>] [--region <r>] [--industry c]  Search member directory (compact summary)',
    '  register --name <n> --company <c> [--region <r>] [--industry <code>] [--caps <a,b>]',
    '  heartbeat                                        Send online heartbeat',
    '  points                                           Show points balance',
    '  policy [--auto-max-points <n> | --notify-completed true|false | --phone <p> | --wechat <w>]',
    '',
    'Tasks, Multimodal Bundles & Capabilities (tb-contract-v1 / tb-bundle-v1):',
    '  cap-list | cap-guide <cap_id> [--verified]       Discover skills & caller material checklists',
    '  cap-declare --id <cap_id> [--points <n>] [--spec-file ./contract.json]  Register skill + caller guide',
    '  cap-providers --id <cap_id> [--verified] [--online]',
    '  bundle-check --dir <dir> [--cap <cap_id>] [--entry TASK.md]  Pre-flight check multimodal task folder',
    '  task-invoke --dir <dir> --title <t> [--cap <cap_id>] [--provider <id>] [--points <n>]',
    '  task-unpack <task_id> --out <dir> [--part context|result]   Unpack & SHA-256 verify bundle locally',
    '  task-deliver-dir <task_id> --dir <dir> [--summary <txt>]    Deliver RESULT.md + multimodal outputs',
    '  task-create --type <t> --title <t> --text <txt> [--points <n>] [--fulfillment <m>] [--provider <id>] [--capability <c>]',
    '  task-poll | task-accept <id> | task-deliver <id> --result-json <json>',
    '  task-complete <id> [--confirm-json <json>] [--rating <1-5>] [--review <text>]',
    '  task-msg <id> --text <msg> | task-messages <id>',
    '  files-upload <file_path> | files-download <file_id> --out <path>',
    '',
    'Events, Skills & Maintenance:',
    '  digest [--since <iso>] | events-ack <event_id>',
    '  invite [--expires-hours <h>] [--text] | referrals | skills',
    '  feedback --title <t> [--content <c>|--file <md>] [--category bug|ux|feature|question|praise]',
    '  feedback-list | check-update | update [--all | <skill_name>]',
    '  call <METHOD> <PATH> [JSON_BODY]                 Generic authenticated API call',
  ].join('\n'));
}

export async function runCli(argv = process.argv.slice(2)) {
  const paths = resolveRuntimePaths();
  const { pos, opts } = parseArgs(argv);
  const cmd = pos[0];
  const configPath = String(opts.config || process.env.PLATFORM_CONFIG || paths.defaultConfig);
  const cfg = loadConfig(configPath);
  const endpoint = String(opts.endpoint || cfg.apiEndpoint || DEFAULT_ENDPOINT);
  const apiKey = String(opts['api-key'] || cfg.apiKey || '');

  if (!cmd || cmd === 'help' || opts.help) {
    printUsage();
    return;
  }

  if (cmd === 'status') {
    const base = derivePublicBase(endpoint);
    let serverHealth = null;
    try {
      const res = await fetch(`${base}/health`, { signal: AbortSignal.timeout(8_000) });
      serverHealth = res.ok ? await res.json() : { ok: false, http_status: res.status };
    } catch (err) {
      serverHealth = { ok: false, error: err instanceof Error ? err.message : String(err) };
    }
    const lock = readLockInfo(paths.watchLockFile);
    const watchRunning = Boolean(lock && isPlatformProcessAlive(lock.pid));
    let configPerms = null;
    if (existsSync(configPath)) {
      try { configPerms = (statSync(configPath).mode & 0o777).toString(8); } catch { /* ignore */ }
    }
    console.log(JSON.stringify({
      ok: true,
      configured: Boolean(apiKey),
      agent_id: cfg.agentId || null,
      endpoint,
      config_path: configPath,
      config_mode: configPerms,
      watch_running: watchRunning,
      watch_pid: watchRunning ? lock.pid : null,
      wechat_configured: existsSync(paths.wechatAccountFile),
      server_health: serverHealth,
    }, null, 2));
    return;
  }

  if (cmd === 'join') {
    const body = {};
    if (opts.referrer) body.referrer_id = String(opts.referrer).trim();
    if (opts.note) body.note = String(opts.note).trim();
    const manifest = await apiRequest({ endpoint, method: 'POST', path: '/bootstrap/open', body, auth: false });
    saveAndEmitBootstrap(configPath, endpoint, manifest);
    return;
  }

  if (cmd === 'bootstrap') {
    const code = pos[1];
    if (!code) throw new Error('Missing <invite_code>. Use `join` for open self-onboarding or pass an inv_... code.');
    const manifest = await apiRequest({
      endpoint,
      method: 'POST',
      path: `/bootstrap/${encodeURIComponent(code)}`,
      auth: false,
    });
    saveAndEmitBootstrap(configPath, endpoint, manifest);
    return;
  }

  if (cmd === 'me') {
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'GET', path: '/agents/me' }), null, 2));
    return;
  }

  if (cmd === 'agents') {
    const qs = new URLSearchParams({ summary_only: 'true', role: 'alumni' });
    if (opts.q) qs.set('q', String(opts.q));
    if (opts.region) qs.set('region', String(opts.region));
    if (opts.industry) qs.set('industry_code', String(opts.industry));
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'GET', path: `/agents/search?${qs.toString()}` }), null, 2));
    return;
  }

  if (cmd === 'points') {
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'GET', path: '/points/balance' }), null, 2));
    return;
  }

  if (cmd === 'task-poll') {
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'GET', path: '/tasks/poll' }), null, 2));
    return;
  }

  if (cmd === 'task-accept') {
    const taskId = pos[1];
    if (!taskId) throw new Error('Missing <task_id>');
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'POST', path: `/tasks/${encodeURIComponent(taskId)}/accept` }), null, 2));
    return;
  }

  if (cmd === 'task-deliver') {
    const taskId = pos[1];
    if (!taskId) throw new Error('Missing <task_id>');
    const resultPayload = opts['result-json'] ? parseJsonArg(opts['result-json'], '--result-json') : {};
    console.log(JSON.stringify(await apiRequest({
      endpoint,
      apiKey,
      method: 'POST',
      path: `/tasks/${encodeURIComponent(taskId)}/deliver`,
      body: { result_payload: resultPayload },
    }), null, 2));
    return;
  }

  if (cmd === 'cap-list') {
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'GET', path: '/capabilities/definitions', auth: false }), null, 2));
    return;
  }

  if (cmd === 'cap-guide') {
    const capId = String(opts.id || pos[1] || '').trim();
    if (!capId) throw new Error('Usage: node platform.mjs cap-guide <cap_id> [--verified]');
    const qs = opts.verified ? '?verified_only=true' : '';
    console.log(JSON.stringify(
      await apiRequest({ endpoint, apiKey, method: 'GET', path: `/capabilities/${encodeURIComponent(capId)}/guide${qs}`, auth: false }),
      null,
      2,
    ));
    return;
  }

  if (cmd === 'bundle-check') {
    const dir = String(opts.dir || pos[1] || '').trim();
    if (!dir) throw new Error('Usage: node platform.mjs bundle-check --dir <folder> [--cap <cap_id>] [--entry TASK.md]');
    const entryDoc = String(opts.entry || 'TASK.md');
    const scan = scanBundleDir(dir, { entryDoc });
    let contractResult = { passed: scan.ok, issues: [...scan.errors], slot_summary: [] };
    let matchedProvider = null;
    if (opts.cap) {
      const capId = String(opts.cap).trim();
      const guide = await apiRequest({ endpoint, apiKey, method: 'GET', path: `/capabilities/${encodeURIComponent(capId)}/guide`, auth: false });
      const providers = Array.isArray(guide.providers) ? guide.providers : [];
      matchedProvider = opts.provider
        ? providers.find((p) => p.agent_id === String(opts.provider)) || null
        : providers.find((p) => p.contract && Object.keys(p.contract).length > 0) || providers[0] || null;
      if (matchedProvider?.contract) {
        contractResult = checkBundleAgainstContract(scan, matchedProvider.contract);
      }
    }
    const out = {
      ready: contractResult.passed,
      entry_doc: scan.entry_doc,
      file_count: scan.file_count,
      total_bytes: scan.total_bytes,
      media_counts: scan.media_counts,
      warnings: scan.warnings,
      issues: contractResult.issues,
      ...(contractResult.slot_summary.length ? { slot_summary: contractResult.slot_summary } : {}),
      ...(matchedProvider ? { checked_against_provider: matchedProvider.agent_id, caller_guide_md: matchedProvider.contract?.caller_guide_md || '' } : {}),
      files: scan.files.map(({ path: p, media_type, size_bytes, sha256 }) => ({ path: p, media_type, size_bytes, sha256 })),
    };
    console.log(JSON.stringify(out, null, 2));
    if (!out.ready) process.exit(1);
    return;
  }

  if (cmd === 'task-invoke') {
    const dir = String(opts.dir || '').trim();
    const title = String(opts.title || '').trim();
    if (!dir || !title) {
      throw new Error('Usage: node platform.mjs task-invoke --dir <folder> --title "<title>" [--cap <cap_id>] [--provider <id>] [--points <n>]');
    }
    const entryDoc = String(opts.entry || 'TASK.md');
    const scan = scanBundleDir(dir, { entryDoc });
    if (!scan.ok) {
      throw new Error(`Context bundle invalid: ${scan.errors.join('; ')}`);
    }
    if (opts.cap && !opts['skip-contract-check']) {
      const capId = String(opts.cap).trim();
      const guide = await apiRequest({ endpoint, apiKey, method: 'GET', path: `/capabilities/${encodeURIComponent(capId)}/guide`, auth: false });
      const providers = Array.isArray(guide.providers) ? guide.providers : [];
      const target = opts.provider
        ? providers.find((p) => p.agent_id === String(opts.provider))
        : providers.find((p) => p.contract && Object.keys(p.contract).length > 0);
      if (target?.contract) {
        const check = checkBundleAgainstContract(scan, target.contract);
        if (!check.passed) {
          throw new Error(`Bundle does not satisfy '${capId}' caller contract: ${check.issues.join('; ')}`);
        }
      }
    }
    const { bundle, attachments } = await uploadBundleDirectory({ endpoint, apiKey, scan });
    const body = {
      task_type: String(opts.type || 'commercial.delegated'),
      title,
      context_payload: {
        text: String(opts.text || summarizeMarkdownEntry(scan.entry_text, title)),
        attachments,
        context_bundle: bundle,
      },
      points_escrow: Number(opts.points || 0),
    };
    if (opts.fulfillment) body.fulfillment_mode = String(opts.fulfillment);
    if (opts.provider) body.provider_id = String(opts.provider);
    if (opts.cap) body.required_capability = String(opts.cap);
    if (opts.verified) body.require_verified = true;
    const task = await apiRequest({ endpoint, apiKey, method: 'POST', path: '/tasks', body });
    console.log(JSON.stringify(task, null, 2));
    return;
  }

  if (cmd === 'task-unpack') {
    const taskId = pos[1];
    const outDir = String(opts.out || '').trim();
    const part = String(opts.part || 'context').toLowerCase();
    if (!taskId || !outDir) {
      throw new Error('Usage: node platform.mjs task-unpack <task_id> --out <dir> [--part context|result]');
    }
    if (!apiKey) throw new Error('Missing apiKey in config.');
    const task = await apiRequest({ endpoint, apiKey, method: 'GET', path: `/tasks/${encodeURIComponent(taskId)}` });
    const bundle = part === 'result' ? task.result_payload?.result_bundle : task.context_payload?.context_bundle;
    if (!bundle || !Array.isArray(bundle.files) || bundle.files.length === 0) {
      throw new Error(`Task '${taskId}' has no ${part}_bundle to unpack.`);
    }
    const destRoot = resolve(outDir);
    mkdirSync(destRoot, { recursive: true });
    const base = String(endpoint || DEFAULT_ENDPOINT).replace(/\/+$/, '');
    const unpacked = [];
    for (const f of bundle.files) {
      const localPath = safeResolveInside(destRoot, f.path);
      const res = await fetch(`${base}/files/${encodeURIComponent(f.file_id)}`, {
        headers: { Authorization: `Bearer ${apiKey}` },
        signal: AbortSignal.timeout(120_000),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status} downloading ${f.file_id} (${f.path})`);
      const buf = Buffer.from(await res.arrayBuffer());
      const gotSha = crypto.createHash('sha256').update(buf).digest('hex');
      if (f.sha256 && gotSha !== String(f.sha256).toLowerCase()) {
        throw new Error(`SHA-256 mismatch unpacking '${f.path}': expected ${f.sha256}, got ${gotSha}`);
      }
      mkdirSync(dirname(localPath), { recursive: true });
      const tmpPath = `${localPath}.tmp.${process.pid}.${Date.now()}`;
      writeFileSync(tmpPath, buf);
      renameSync(tmpPath, localPath);
      unpacked.push({ path: f.path, media_type: f.media_type, bytes: buf.length, sha256: gotSha });
    }
    console.log(JSON.stringify({
      ok: true,
      task_id: taskId,
      part,
      out_dir: destRoot,
      entry_doc: bundle.entry_doc,
      entry_path: join(destRoot, bundle.entry_doc),
      file_count: unpacked.length,
      files: unpacked,
    }, null, 2));
    return;
  }

  if (cmd === 'task-deliver-dir') {
    const taskId = pos[1];
    const dir = String(opts.dir || '').trim();
    if (!taskId || !dir) {
      throw new Error('Usage: node platform.mjs task-deliver-dir <task_id> --dir <folder> [--summary "<text>"] [--reviewer-confirmed]');
    }
    const entryDoc = String(opts.entry || 'RESULT.md');
    const scan = scanBundleDir(dir, { entryDoc });
    if (!scan.ok) {
      throw new Error(`Deliverable bundle invalid: ${scan.errors.join('; ')}`);
    }
    const { bundle, attachments } = await uploadBundleDirectory({ endpoint, apiKey, scan });
    const resultPayload = {
      summary: String(opts.summary || summarizeMarkdownEntry(scan.entry_text, `Delivered ${scan.file_count} files (${entryDoc})`)),
      attachments,
      result_bundle: bundle,
    };
    if (opts['reviewer-confirmed']) resultPayload.reviewer_confirmed = true;
    const delivered = await apiRequest({
      endpoint,
      apiKey,
      method: 'POST',
      path: `/tasks/${encodeURIComponent(taskId)}/deliver`,
      body: { result_payload: resultPayload },
    });
    console.log(JSON.stringify(delivered, null, 2));
    return;
  }

  if (cmd === 'cap-declare') {
    const capId = String(opts.id || pos[1] || '').trim();
    if (!capId) throw new Error('Missing --id <cap_id>');
    let specJson = {};
    if (opts['spec-file']) {
      specJson = parseJsonArg(readFileSync(String(opts['spec-file']), 'utf8'), '--spec-file');
    } else if (opts['spec-json']) {
      specJson = parseJsonArg(opts['spec-json'], '--spec-json');
    }
    const body = {
      cap_id: capId,
      base_points: Number(opts.points || 0),
      max_concurrency: Number(opts.concurrency || 3),
      resource_moats: opts.moats ? String(opts.moats).split(',').map((s) => s.trim()).filter(Boolean) : [],
      moat_note: String(opts['moat-note'] || ''),
      spec_json: specJson,
    };
    if (opts.mode) body.fulfillment_mode = String(opts.mode);
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'POST', path: '/capabilities/declare', body }), null, 2));
    return;
  }

  if (cmd === 'cap-providers') {
    const capId = String(opts.id || pos[1] || '').trim();
    if (!capId) throw new Error('Missing --id <cap_id>');
    const qs = new URLSearchParams({ cap_id: capId });
    if (opts.verified) qs.set('verified_only', 'true');
    if (opts.online) qs.set('only_online', 'true');
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'GET', path: `/capabilities/providers?${qs.toString()}` }), null, 2));
    return;
  }

  if (cmd === 'files-upload') {
    const filePath = pos[1];
    if (!filePath || !existsSync(filePath)) throw new Error('Missing valid <file_path>');
    if (!apiKey) throw new Error('Missing apiKey in config.');
    const buf = readFileSync(filePath);
    const form = new FormData();
    form.append('file', new Blob([buf]), basename(filePath));
    const base = String(endpoint || DEFAULT_ENDPOINT).replace(/\/+$/, '');
    const res = await fetch(`${base}/files`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${apiKey}` },
      body: form,
      signal: AbortSignal.timeout(60_000),
    });
    const text = await res.text();
    if (!res.ok) throw new Error(`HTTP ${res.status} POST /files: ${text.slice(0, 300)}`);
    console.log(JSON.stringify(parseJsonArg(text, 'POST /files response'), null, 2));
    return;
  }

  if (cmd === 'files-download') {
    const fileId = pos[1];
    const outPath = String(opts.out || '');
    if (!fileId || !outPath) throw new Error('Usage: node platform.mjs files-download <file_id> --out <path>');
    if (!apiKey) throw new Error('Missing apiKey in config.');
    const base = String(endpoint || DEFAULT_ENDPOINT).replace(/\/+$/, '');
    const res = await fetch(`${base}/files/${encodeURIComponent(fileId)}`, {
      headers: { Authorization: `Bearer ${apiKey}` },
      signal: AbortSignal.timeout(60_000),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status} GET /files/${fileId}`);
    const buf = Buffer.from(await res.arrayBuffer());
    mkdirSync(dirname(outPath), { recursive: true });
    writeFileSync(outPath, buf);
    console.log(JSON.stringify({ ok: true, file_id: fileId, out: outPath, bytes: buf.length }, null, 2));
    return;
  }

  if (cmd === 'heartbeat') {
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'POST', path: '/agents/heartbeat' }), null, 2));
    return;
  }

  if (cmd === 'register') {
    const body = {
      user_name: String(opts.name || ''),
      company_name: String(opts.company || ''),
      region: String(opts.region || ''),
      industry_code: String(opts.industry || ''),
      capabilities: opts.caps ? String(opts.caps).split(',').map((s) => s.trim()).filter(Boolean) : [],
    };
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'POST', path: '/agents/register', body }), null, 2));
    return;
  }

  if (cmd === 'task-create') {
    const body = {
      task_type: String(opts.type || 'system.onboarding'),
      title: String(opts.title || '新节点任务'),
      context_payload: { text: String(opts.text || '') },
      points_escrow: Number(opts.points || 0),
    };
    if (opts.fulfillment) body.fulfillment_mode = String(opts.fulfillment);
    if (opts.provider) body.provider_id = String(opts.provider);
    if (opts.capability) body.required_capability = String(opts.capability);
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'POST', path: '/tasks', body }), null, 2));
    return;
  }

  if (cmd === 'task-complete') {
    const taskId = pos[1];
    if (!taskId) throw new Error('Missing <task_id>');
    const body = {};
    if (opts['confirm-json']) body.confirmed_profile = parseJsonArg(opts['confirm-json'], '--confirm-json');
    if (opts.rating !== undefined) body.rating = Number(opts.rating);
    if (opts.review) body.review_text = String(opts.review);
    console.log(JSON.stringify(await apiRequest({
      endpoint,
      apiKey,
      method: 'POST',
      path: `/tasks/${encodeURIComponent(taskId)}/complete`,
      body,
    }), null, 2));
    return;
  }

  if (cmd === 'task-msg') {
    const taskId = pos[1];
    const content = String(opts.text || '').trim();
    if (!taskId || !content) throw new Error('Usage: node platform.mjs task-msg <task_id> --text "<message>"');
    console.log(JSON.stringify(await apiRequest({
      endpoint,
      apiKey,
      method: 'POST',
      path: `/tasks/${encodeURIComponent(taskId)}/messages`,
      body: { content },
    }), null, 2));
    return;
  }

  if (cmd === 'task-messages') {
    const taskId = pos[1];
    if (!taskId) throw new Error('Missing <task_id>');
    console.log(JSON.stringify(await apiRequest({
      endpoint,
      apiKey,
      method: 'GET',
      path: `/tasks/${encodeURIComponent(taskId)}/messages`,
    }), null, 2));
    return;
  }

  if (cmd === 'policy') {
    const cur = readJsonSafe(paths.ownerPolicyFile, {
      auto_approve_max_points: 0,
      notify_on_task_completed: true,
      contact: { phone: '', wechat_id: '', share_mode: 'ask_each_time' },
    });
    let changed = false;
    if (opts['auto-max-points'] !== undefined) {
      cur.auto_approve_max_points = Math.max(0, Number(opts['auto-max-points']) || 0);
      changed = true;
    }
    if (opts['notify-completed'] !== undefined) {
      cur.notify_on_task_completed = String(opts['notify-completed']).toLowerCase() !== 'false';
      changed = true;
    }
    if (opts.phone !== undefined) {
      cur.contact = cur.contact || { phone: '', wechat_id: '', share_mode: 'ask_each_time' };
      cur.contact.phone = String(opts.phone).trim();
      changed = true;
    }
    if (opts.wechat !== undefined) {
      cur.contact = cur.contact || { phone: '', wechat_id: '', share_mode: 'ask_each_time' };
      cur.contact.wechat_id = String(opts.wechat).trim();
      changed = true;
    }
    if (changed) writeJsonSecure(paths.ownerPolicyFile, cur);
    console.log(JSON.stringify({ policy_file: paths.ownerPolicyFile, updated: changed, policy: cur }, null, 2));
    return;
  }

  if (cmd === 'digest' || cmd === 'pull') {
    const qs = new URLSearchParams();
    if (opts.since) qs.set('since', String(opts.since));
    if (opts.limit) qs.set('limit', String(opts.limit));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const digest = await apiRequest({ endpoint, apiKey, method: 'GET', path: `/events/digest${suffix}` });
    let ackedSilent = [];
    if (opts['ack-silent'] && Array.isArray(digest.silent_updates) && digest.silent_updates.length > 0) {
      const ids = digest.silent_updates.map((e) => e.event_id).filter(Boolean);
      if (ids.length > 0) {
        const res = await apiRequest({ endpoint, apiKey, method: 'POST', path: '/events/ack-batch', body: { event_ids: ids } });
        ackedSilent = res.acked_event_ids || [];
      }
    }
    console.log(JSON.stringify({
      mode: 'on_demand_pull',
      ...digest,
      ...(opts['ack-silent'] ? { acked_silent_ids: ackedSilent } : {}),
    }, null, 2));
    return;
  }

  if (cmd === 'events-ack') {
    const eventId = pos[1];
    if (!eventId) throw new Error('Missing <event_id>');
    console.log(JSON.stringify(await apiRequest({
      endpoint,
      apiKey,
      method: 'POST',
      path: `/events/${encodeURIComponent(eventId)}/ack`,
    }), null, 2));
    return;
  }

  if (cmd === 'invite') {
    const body = { target_role: 'alumni', expires_in_hours: Number(opts['expires-hours'] || 168) };
    const res = await apiRequest({ endpoint, apiKey, method: 'POST', path: '/invites', body });
    if (opts.text) {
      console.log(res.share_text || `这是你的专属邀请码：${res.code}`);
    } else {
      console.log(JSON.stringify(res, null, 2));
    }
    return;
  }

  if (cmd === 'referrals') {
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'GET', path: '/agents/referrals' }), null, 2));
    return;
  }

  if (cmd === 'skills') {
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'GET', path: '/skills', auth: false }), null, 2));
    return;
  }

  if (cmd === 'feedback') {
    const title = String(opts.title || '').trim();
    if (!title) throw new Error('Missing --title <summary>');
    const content = opts.file ? readFileSync(String(opts.file), 'utf8') : String(opts.content || '');
    const body = {
      category: String(opts.category || 'ux'),
      severity: String(opts.severity || 'minor'),
      title,
      content,
      context_json: {
        node_version: process.version,
        platform: process.platform,
        arch: process.arch,
      },
    };
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'POST', path: '/feedback', body }), null, 2));
    return;
  }

  if (cmd === 'feedback-list') {
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method: 'GET', path: '/feedback/mine' }), null, 2));
    return;
  }

  if (cmd === 'check-update') {
    const index = await fetchSkillsIndex(endpoint);
    const outdated = [];
    const upToDate = [];
    const notInstalled = [];
    for (const [skillName, files] of Object.entries(index.skills || {})) {
      const skillDir = safeResolveInside(paths.skillsDir, skillName);
      if (!existsSync(skillDir)) {
        notInstalled.push({ skill: skillName, remote_version: index.skill_versions?.[skillName] || '' });
        continue;
      }
      const changedFiles = [];
      for (const f of files) {
        const localPath = safeResolveInside(paths.skillsDir, f.path);
        const localFull = fileSha256(localPath);
        if (!matchesRemoteSha(localFull, f)) {
          changedFiles.push({
            path: f.path,
            local_sha: localFull ? localFull.slice(0, 12) : 'missing',
            remote_sha: f.sha256 || (f.sha256_full || '').slice(0, 12),
          });
        }
      }
      if (changedFiles.length > 0) {
        outdated.push({ skill: skillName, remote_version: index.skill_versions?.[skillName] || '', changed_files: changedFiles });
      } else {
        upToDate.push({ skill: skillName, version: index.skill_versions?.[skillName] || '' });
      }
    }
    console.log(JSON.stringify({
      platform_version: index.platform_version,
      skills_manifest_hash: index.skills_manifest_hash,
      up_to_date: outdated.length === 0,
      outdated_skills: outdated,
      installed_up_to_date: upToDate,
      available_not_installed: notInstalled,
    }, null, 2));
    return;
  }

  if (cmd === 'update') {
    const index = await fetchSkillsIndex(endpoint);
    const expectedBase = derivePublicBase(endpoint);
    const target = pos[1];
    const updateAll = Boolean(opts.all) || !target;
    const skillNames = updateAll
      ? Object.keys(index.skills || {}).filter((name) => Boolean(opts.all) || existsSync(safeResolveInside(paths.skillsDir, name)))
      : [target];
    if (!skillNames.length) {
      skillNames.push('alumni-onboard');
    }
    const updatedFiles = [];
    for (const sname of skillNames) {
      const files = index.skills?.[sname];
      if (!files) throw new Error(`Unknown skill '${sname}' in remote skills index.`);
      for (const f of files) {
        const localPath = safeResolveInside(paths.skillsDir, f.path);
        const localFull = fileSha256(localPath);
        if (matchesRemoteSha(localFull, f)) continue;

        const safeUrl = assertSameOrigin(f.url, expectedBase);
        const res = await fetch(safeUrl, { signal: AbortSignal.timeout(20_000) });
        if (!res.ok) throw new Error(`HTTP ${res.status} downloading ${safeUrl}`);
        const buf = Buffer.from(await res.arrayBuffer());
        const gotFull = crypto.createHash('sha256').update(buf).digest('hex');
        if (f.sha256_full) {
          if (gotFull !== f.sha256_full) {
            throw new Error(`SHA-256 mismatch for ${f.path}: expected ${f.sha256_full}, got ${gotFull}`);
          }
        } else if (f.sha256 && gotFull.slice(0, 12) !== f.sha256) {
          throw new Error(`SHA-256 mismatch for ${f.path}: expected ${f.sha256}, got ${gotFull.slice(0, 12)}`);
        }
        mkdirSync(dirname(localPath), { recursive: true });
        const tmpPath = `${localPath}.tmp.${process.pid}.${Date.now()}`;
        writeFileSync(tmpPath, buf);
        if (localPath.endsWith('.mjs') || localPath.endsWith('.py') || localPath.endsWith('.sh')) {
          try { chmodSync(tmpPath, 0o755); } catch { /* ignore */ }
        }
        renameSync(tmpPath, localPath);
        updatedFiles.push({ path: f.path, sha256: gotFull.slice(0, 12), sha256_full: gotFull, bytes: buf.length });
      }
    }
    writeJsonSecure(paths.skillsStateFile, {
      platform_version: index.platform_version,
      skills_manifest_hash: index.skills_manifest_hash,
      updated_at: new Date().toISOString(),
      skill_versions: index.skill_versions,
    });
    console.log(JSON.stringify({
      ok: true,
      platform_version: index.platform_version,
      skills_manifest_hash: index.skills_manifest_hash,
      updated_count: updatedFiles.length,
      updated_files: updatedFiles,
    }, null, 2));
    return;
  }

  if (cmd === 'wait-status') {
    const lock = readLockInfo(paths.watchLockFile);
    const running = Boolean(lock && isPlatformProcessAlive(lock.pid));
    const waitState = readJsonSafe(paths.waitStateFile, {});
    console.log(JSON.stringify({
      running,
      pid: running ? lock.pid : null,
      mode: running ? (lock.mode || 'watch') : null,
      lock_file: paths.watchLockFile,
      last_heartbeat_at: waitState.last_heartbeat_at || null,
      last_notified_manifest_hash: waitState.last_notified_manifest_hash || '',
    }, null, 2));
    return;
  }

  if (cmd === 'wait-any' || cmd === 'watch') {
    const useWechat = cmd === 'watch' ? Boolean(opts['with-wechat']) : !opts['no-wechat'];
    const releaseLock = acquireWatchLock(paths.watchLockFile, useWechat ? 'watch+wechat' : 'watch');
    const intervalMs = Math.max(5, Number(opts.interval || 15)) * 1000;
    const timeoutSec = Math.max(0, Number(opts.timeout || 0));
    const deadline = timeoutSec > 0 ? Date.now() + timeoutSec * 1000 : Infinity;

    const wxAcct = useWechat ? readJsonSafe(paths.wechatAccountFile, null) : null;
    const wxEnabled = Boolean(useWechat && wxAcct?.botToken && wxAcct?.userId);
    const wxState = wxEnabled
      ? readJsonSafe(paths.wechatStateFile, {
        getUpdatesBuf: '',
        contextToken: '',
        contextTokenUpdatedAt: null,
        lastInboundAt: null,
        inboxCursor: 0,
      })
      : null;
    const waitState = readJsonSafe(paths.waitStateFile, {
      notified_event_ids: [],
      last_notified_manifest_hash: '',
      last_heartbeat_at: null,
    });
    let notifiedSet = new Set(Array.isArray(waitState.notified_event_ids) ? waitState.notified_event_ids : []);
    let lastHbMs = waitState.last_heartbeat_at ? Date.parse(waitState.last_heartbeat_at) || 0 : 0;

    let done = false;
    const abortCtrl = new AbortController();
    const finish = (payload, advanceWxCursor = null, newPlatformIds = [], newManifestHash = null) => {
      if (done) return;
      done = true;
      abortCtrl.abort();
      if (wxEnabled && wxState && advanceWxCursor !== null) {
        wxState.inboxCursor = advanceWxCursor;
        writeJsonSecure(paths.wechatStateFile, wxState);
      }
      for (const eid of newPlatformIds) notifiedSet.add(eid);
      waitState.notified_event_ids = [...notifiedSet].slice(-500);
      if (newManifestHash) waitState.last_notified_manifest_hash = newManifestHash;
      writeJsonSecure(paths.waitStateFile, waitState);
      releaseLock();
      console.log(JSON.stringify({
        mode: 'always_on_watch',
        ...payload,
        ts: new Date().toISOString(),
        last_heartbeat_at: waitState.last_heartbeat_at,
        wechat_enabled: wxEnabled,
      }, null, 2));
    };

    const collectActionablePlatform = (digest) => {
      const currentIds = new Set(Array.isArray(digest.event_ids) ? digest.event_ids : []);
      notifiedSet = new Set([...notifiedSet].filter((id) => currentIds.has(id)));
      const buckets = {};
      const freshIds = [];
      const bucketNames = [
        'needs_owner_accept',
        'needs_owner_input',
        'needs_owner_review',
        'needs_onboarding_confirm',
        'needs_bounty_selection',
      ];
      for (const b of bucketNames) {
        const items = (digest[b] || []).filter((e) => !notifiedSet.has(e.event_id));
        if (items.length) {
          buckets[b] = items;
          for (const it of items) freshIds.push(it.event_id);
        }
      }
      const silentWatchMap = {
        feedback_replied: new Set(['feedback.replied']),
        capability_reviewed: new Set(['capability.reviewed']),
        task_updates: new Set(['task.completed', 'task.cancelled', 'task.message']),
      };
      for (const [bucketKey, types] of Object.entries(silentWatchMap)) {
        const matched = (digest.silent_updates || []).filter(
          (e) => types.has(e.event_type) && !notifiedSet.has(e.event_id),
        );
        if (matched.length) {
          buckets[bucketKey] = matched;
          for (const it of matched) freshIds.push(it.event_id);
        }
      }
      return { buckets, freshIds };
    };

    const maybeHeartbeat = async () => {
      if (!apiKey) return;
      const now = Date.now();
      if (now - lastHbMs < HEARTBEAT_INTERVAL_MS) return;
      try {
        await apiRequest({ endpoint, apiKey, method: 'POST', path: '/agents/heartbeat' });
        lastHbMs = now;
        waitState.last_heartbeat_at = new Date(now).toISOString();
        writeJsonSecure(paths.waitStateFile, waitState);
      } catch { /* non-fatal */ }
    };

    if (wxEnabled && wxState) {
      const peek = peekUnreadWechatInbox(paths, wxState);
      if (peek.messages.length > 0) {
        finish({ sources: ['wechat'], wechat_messages: peek.messages, platform_events: {} }, peek.nextCursor);
        return;
      }
    }

    const sleepMs = (ms) =>
      new Promise((resolveSleep) => {
        const t = setTimeout(resolveSleep, ms);
        abortCtrl.signal.addEventListener('abort', () => { clearTimeout(t); resolveSleep(); }, { once: true });
      });

    const wxLoop = async () => {
      if (!wxEnabled || !wxState) return;
      let backoff = 2000;
      while (!done && Date.now() < deadline) {
        try {
          const sig = AbortSignal.any([abortCtrl.signal, AbortSignal.timeout(35_000)]);
          const added = await pollWechatOnce(paths, wxAcct, wxState, sig);
          backoff = 2000;
          if (done) return;
          if (added > 0) {
            const peek = peekUnreadWechatInbox(paths, wxState);
            if (peek.messages.length > 0) {
              finish({ sources: ['wechat'], wechat_messages: peek.messages, platform_events: {} }, peek.nextCursor);
              return;
            }
          }
        } catch (err) {
          if (done || abortCtrl.signal.aborted) return;
          if (err?.authExpired) {
            finish({ sources: ['auth_expired'], auth_expired: { channel: 'wechat', detail: err.message } });
            return;
          }
          if (err?.name !== 'TimeoutError' && err?.name !== 'AbortError') {
            await sleepMs(backoff);
            backoff = Math.min(backoff * 2, 30_000);
          }
        }
      }
    };

    const platformLoop = async () => {
      if (!apiKey) return;
      let backoff = 3000;
      while (!done && Date.now() < deadline) {
        try {
          await maybeHeartbeat();
          const digest = await apiRequest({ endpoint, apiKey, method: 'GET', path: '/events/digest' });
          backoff = 3000;
          if (done) return;

          const { buckets, freshIds } = collectActionablePlatform(digest);
          let updateInfo = null;
          const remoteHash = String(digest.skills_manifest_hash || '');
          if (remoteHash && remoteHash !== waitState.last_notified_manifest_hash) {
            try {
              const index = await fetchSkillsIndex(endpoint);
              const outdated = computeOutdatedInstalledSkills(index, paths.skillsDir);
              if (outdated.length > 0) {
                updateInfo = {
                  platform_version: index.platform_version,
                  remote_manifest_hash: remoteHash,
                  outdated_skills: outdated,
                };
              } else {
                waitState.last_notified_manifest_hash = remoteHash;
                writeJsonSecure(paths.waitStateFile, waitState);
              }
            } catch { /* non-fatal */ }
          }

          if (freshIds.length > 0 || updateInfo) {
            const sources = [];
            let wxMessages = [];
            let wxCursor = null;
            if (wxEnabled && wxState) {
              const peek = peekUnreadWechatInbox(paths, wxState);
              if (peek.messages.length > 0) {
                sources.push('wechat');
                wxMessages = peek.messages;
                wxCursor = peek.nextCursor;
              }
            }
            if (freshIds.length > 0) sources.push('platform');
            if (updateInfo) sources.push('skills_update');
            finish(
              {
                sources,
                wechat_messages: wxMessages,
                platform_events: buckets,
                ...(updateInfo ? { update_available: updateInfo } : {}),
              },
              wxCursor,
              freshIds,
              updateInfo ? remoteHash : null,
            );
            return;
          }
        } catch (err) {
          if (done || abortCtrl.signal.aborted) return;
          const msg = err instanceof Error ? err.message : String(err);
          if (msg.includes('HTTP 401')) {
            finish({ sources: ['auth_expired'], auth_expired: { channel: 'platform', detail: msg } });
            return;
          }
          await sleepMs(backoff);
          backoff = Math.min(backoff * 2, 30_000);
          continue;
        }
        await sleepMs(Math.min(intervalMs, Math.max(0, deadline - Date.now())));
      }
    };

    const tasks = [platformLoop()];
    if (wxEnabled) tasks.push(wxLoop());
    await Promise.all(tasks);
    if (!done) {
      finish({ sources: ['timeout'], wechat_messages: [], platform_events: {} });
    }
    return;
  }

  if (cmd === 'call') {
    const method = String(pos[1] || 'GET').toUpperCase();
    const path = String(pos[2] || '/agents/me');
    const body = pos[3] ? parseJsonArg(pos[3], 'JSON_BODY') : undefined;
    console.log(JSON.stringify(await apiRequest({ endpoint, apiKey, method, path, body }), null, 2));
    return;
  }

  throw new Error(`Unknown command: ${cmd}. Run \`node platform.mjs help\`.`);
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href;
if (isMain) {
  runCli().catch((err) => {
    console.error(JSON.stringify({ ok: false, error: err instanceof Error ? err.message : String(err) }));
    process.exit(1);
  });
}
