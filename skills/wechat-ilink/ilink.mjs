#!/usr/bin/env node
/**
 * Zero-dependency standalone WeChat iLink client, QR PNG generator & wakeup watcher (Node 18+ ESM).
 * Stores credentials and sync cursor under ~/.alumni-platform/wechat-ilink (chmod 600).
 */
import crypto from 'node:crypto';
import { appendFileSync, chmodSync, existsSync, mkdirSync, readFileSync, statSync, unlinkSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { basename, dirname, extname, join } from 'node:path';
import { deflateSync } from 'node:zlib';

const PLATFORM_HOME = process.env.ALUMNI_PLATFORM_HOME || join(homedir(), '.alumni-platform');
const DEFAULT_BASE_URL = process.env.WECHAT_ILINK_BASE_URL || 'https://ilinkai.weixin.qq.com';
const DEFAULT_CDN_BASE_URL = process.env.WECHAT_ILINK_CDN_BASE_URL || 'https://novac2c.cdn.weixin.qq.com/c2c';
const DATA_DIR = process.env.WECHAT_ILINK_DATA_DIR || join(PLATFORM_HOME, 'wechat-ilink');
const PLATFORM_CONFIG_FILE = process.env.PLATFORM_CONFIG || join(PLATFORM_HOME, 'config.json');
const ACCOUNT_FILE = join(DATA_DIR, 'account.json');
const STATE_FILE = join(DATA_DIR, 'state.json');
const INBOX_FILE = join(DATA_DIR, 'inbox.jsonl');
const QR_PNG_FILE = join(DATA_DIR, 'login-qr.png');
const POLL_LOCK_FILE = join(DATA_DIR, 'poll.lock');
const HEARTBEAT_INTERVAL_MS = 180_000;

const ILINK_BOT_TYPE = '3';
const ILINK_APP_ID = 'bot';
const CHANNEL_VERSION = '2.4.10';
const ILINK_CLIENT_VERSION = String(((2 & 0xff) << 16) | ((4 & 0xff) << 8) | (10 & 0xff));

// --- Minimal ISO/IEC 18004 QR Code (Byte mode, ECC Level L, Versions 1..10) + PNG writer ---
// [totalDataCodewords, ecPerBlock, g1Blocks, g1Data, g2Blocks, g2Data, alignCoords]
const QR_SPEC_L = [
  null,
  [19, 7, 1, 19, 0, 0, []],
  [34, 10, 1, 34, 0, 0, [6, 18]],
  [55, 15, 1, 55, 0, 0, [6, 22]],
  [80, 20, 1, 80, 0, 0, [6, 26]],
  [108, 26, 1, 108, 0, 0, [6, 30]],
  [136, 18, 2, 68, 0, 0, [6, 34]],
  [156, 20, 2, 78, 0, 0, [6, 22, 38]],
  [194, 24, 2, 97, 0, 0, [6, 24, 42]],
  [232, 30, 2, 116, 0, 0, [6, 26, 46]],
  [274, 18, 2, 68, 2, 69, [6, 28, 50]],
];

const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);
(() => {
  let x = 1;
  for (let i = 0; i < 255; i += 1) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i += 1) GF_EXP[i] = GF_EXP[i - 255];
})();

function gfMul(a, b) {
  return a === 0 || b === 0 ? 0 : GF_EXP[GF_LOG[a] + GF_LOG[b]];
}

function rsGenerator(degree) {
  let poly = [1];
  for (let i = 0; i < degree; i += 1) {
    const next = new Array(poly.length + 1).fill(0);
    const factor = GF_EXP[i];
    for (let j = 0; j < poly.length; j += 1) {
      next[j] ^= poly[j];
      next[j + 1] ^= gfMul(poly[j], factor);
    }
    poly = next;
  }
  return poly;
}

function rsRemainder(data, ecLen) {
  const gen = rsGenerator(ecLen);
  const res = new Uint8Array(ecLen);
  for (const byte of data) {
    const factor = byte ^ res[0];
    res.copyWithin(0, 1);
    res[ecLen - 1] = 0;
    if (factor !== 0) {
      for (let j = 0; j < ecLen; j += 1) res[j] ^= gfMul(gen[j + 1], factor);
    }
  }
  return res;
}

function bchFormat(mask) {
  // ECC L = 01
  const data = (0b01 << 3) | (mask & 7);
  let rem = data << 10;
  for (let i = 14; i >= 10; i -= 1) {
    if ((rem >> i) & 1) rem ^= 0x537 << (i - 10);
  }
  return ((data << 10) | rem) ^ 0x5412;
}

function bchVersion(ver) {
  let rem = ver << 12;
  for (let i = 17; i >= 12; i -= 1) {
    if ((rem >> i) & 1) rem ^= 0x1f25 << (i - 12);
  }
  return (ver << 12) | rem;
}

function encodeQrMatrix(text) {
  const bytes = Buffer.from(String(text), 'utf8');
  let ver = 0;
  for (let v = 1; v <= 10; v += 1) {
    const lenBits = v < 10 ? 8 : 16;
    const neededBits = 4 + lenBits + bytes.length * 8;
    if (Math.ceil(neededBits / 8) <= QR_SPEC_L[v][0]) {
      ver = v;
      break;
    }
  }
  if (!ver) throw new Error(`QR text too long (${bytes.length} bytes > 271)`);

  const [totalData, ecLen, g1B, g1D, g2B, g2D, alignCoords] = QR_SPEC_L[ver];
  const bits = [];
  const pushBits = (val, n) => {
    for (let i = n - 1; i >= 0; i -= 1) bits.push((val >> i) & 1);
  };
  pushBits(0b0100, 4); // Byte mode
  pushBits(bytes.length, ver < 10 ? 8 : 16);
  for (const b of bytes) pushBits(b, 8);
  const maxBits = totalData * 8;
  pushBits(0, Math.min(4, maxBits - bits.length));
  while (bits.length % 8 !== 0) bits.push(0);
  const dataCW = [];
  for (let i = 0; i < bits.length; i += 8) {
    let v = 0;
    for (let j = 0; j < 8; j += 1) v = (v << 1) | bits[i + j];
    dataCW.push(v);
  }
  for (let pad = 0; dataCW.length < totalData; pad ^= 1) dataCW.push(pad ? 0x11 : 0xec);

  const blocks = [];
  const ecBlocks = [];
  let offset = 0;
  for (let i = 0; i < g1B; i += 1) {
    const blk = dataCW.slice(offset, offset + g1D);
    offset += g1D;
    blocks.push(blk);
    ecBlocks.push(rsRemainder(blk, ecLen));
  }
  for (let i = 0; i < g2B; i += 1) {
    const blk = dataCW.slice(offset, offset + g2D);
    offset += g2D;
    blocks.push(blk);
    ecBlocks.push(rsRemainder(blk, ecLen));
  }
  const finalCW = [];
  const maxDataLen = Math.max(g1D, g2D);
  for (let i = 0; i < maxDataLen; i += 1) {
    for (const b of blocks) if (i < b.length) finalCW.push(b[i]);
  }
  for (let i = 0; i < ecLen; i += 1) {
    for (const e of ecBlocks) finalCW.push(e[i]);
  }

  const size = ver * 4 + 17;
  const mod = Array.from({ length: size }, () => new Uint8Array(size));
  const isFn = Array.from({ length: size }, () => new Uint8Array(size));
  const setFn = (r, c, v) => {
    if (r >= 0 && r < size && c >= 0 && c < size) {
      mod[r][c] = v ? 1 : 0;
      isFn[r][c] = 1;
    }
  };

  const drawFinder = (r0, c0) => {
    for (let dr = -1; dr <= 7; dr += 1) {
      for (let dc = -1; dc <= 7; dc += 1) {
        const inside = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
        const dark =
          inside &&
          (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
        setFn(r0 + dr, c0 + dc, dark ? 1 : 0);
      }
    }
  };
  drawFinder(0, 0);
  drawFinder(0, size - 7);
  drawFinder(size - 7, 0);

  for (let i = 8; i < size - 8; i += 1) {
    setFn(6, i, i % 2 === 0 ? 1 : 0);
    setFn(i, 6, i % 2 === 0 ? 1 : 0);
  }
  for (const r of alignCoords) {
    for (const c of alignCoords) {
      if ((r === 6 && c === 6) || (r === 6 && c === size - 7) || (r === size - 7 && c === 6)) continue;
      for (let dr = -2; dr <= 2; dr += 1) {
        for (let dc = -2; dc <= 2; dc += 1) {
          const d = Math.max(Math.abs(dr), Math.abs(dc));
          setFn(r + dr, c + dc, d === 0 || d === 2 ? 1 : 0);
        }
      }
    }
  }
  // Reserve format areas + dark module
  for (let i = 0; i < 9; i += 1) {
    if (!isFn[8][i]) setFn(8, i, 0);
    if (!isFn[i][8]) setFn(i, 8, 0);
  }
  for (let i = size - 8; i < size; i += 1) {
    setFn(8, i, 0);
    setFn(i, 8, 0);
  }
  setFn(size - 8, 8, 1);

  if (ver >= 7) {
    const vBits = bchVersion(ver);
    for (let i = 0; i < 18; i += 1) {
      const bit = (vBits >> i) & 1;
      const a = Math.floor(i / 3);
      const b = size - 11 + (i % 3);
      setFn(a, b, bit);
      setFn(b, a, bit);
    }
  }

  // Place data bits in zigzag
  let bitIdx = 0;
  const totalBits = finalCW.length * 8;
  for (let right = size - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    const upward = ((right + 1) & 2) === 0;
    for (let i = 0; i < size; i += 1) {
      const r = upward ? size - 1 - i : i;
      for (let j = 0; j < 2; j += 1) {
        const c = right - j;
        if (!isFn[r][c]) {
          let bit = 0;
          if (bitIdx < totalBits) {
            bit = (finalCW[bitIdx >> 3] >> (7 - (bitIdx & 7))) & 1;
            bitIdx += 1;
          }
          mod[r][c] = bit;
        }
      }
    }
  }

  const maskFn = (m, r, c) => {
    switch (m) {
      case 0: return (r + c) % 2 === 0;
      case 1: return r % 2 === 0;
      case 2: return c % 3 === 0;
      case 3: return (r + c) % 3 === 0;
      case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
      case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
      case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
      default: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
    }
  };

  const applyFormat = (grid, m) => {
    const f = bchFormat(m);
    for (let i = 0; i <= 5; i += 1) grid[i][8] = (f >> i) & 1;
    grid[7][8] = (f >> 6) & 1;
    grid[8][8] = (f >> 7) & 1;
    grid[8][7] = (f >> 8) & 1;
    for (let i = 9; i < 15; i += 1) grid[8][14 - i] = (f >> i) & 1;
    for (let i = 0; i < 8; i += 1) grid[8][size - 1 - i] = (f >> i) & 1;
    for (let i = 8; i < 15; i += 1) grid[size - 15 + i][8] = (f >> i) & 1;
  };

  let bestGrid = null;
  let bestScore = Infinity;
  for (let m = 0; m < 8; m += 1) {
    const g = mod.map((row, r) => row.map((v, c) => (isFn[r][c] ? v : v ^ (maskFn(m, r, c) ? 1 : 0))));
    applyFormat(g, m);
    let score = 0;
    let dark = 0;
    for (let r = 0; r < size; r += 1) {
      let runR = 1;
      let runC = 1;
      for (let c = 0; c < size; c += 1) {
        if (g[r][c]) dark += 1;
        if (c > 0) {
          runR = g[r][c] === g[r][c - 1] ? runR + 1 : 1;
          if (runR === 5) score += 3;
          else if (runR > 5) score += 1;
          runC = g[c][r] === g[c - 1][r] ? runC + 1 : 1;
          if (runC === 5) score += 3;
          else if (runC > 5) score += 1;
        }
        if (r > 0 && c > 0 && g[r][c] === g[r - 1][c] && g[r][c] === g[r][c - 1] && g[r][c] === g[r - 1][c - 1]) {
          score += 3;
        }
      }
    }
    const pct = Math.abs((dark * 100) / (size * size) - 50);
    score += Math.floor(pct / 5) * 10;
    if (score < bestScore) {
      bestScore = score;
      bestGrid = g;
    }
  }
  return bestGrid;
}

const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i += 1) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const typeBuf = Buffer.from(type, 'ascii');
  const lenBuf = Buffer.alloc(4);
  lenBuf.writeUInt32BE(data.length, 0);
  const crcBuf = Buffer.alloc(4);
  crcBuf.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([lenBuf, typeBuf, data, crcBuf]);
}

function renderQrAscii(grid) {
  const n = grid.length;
  const pad = 2;
  const full = n + pad * 2;
  const at = (r, c) => {
    const rr = r - pad;
    const cc = c - pad;
    return rr >= 0 && rr < n && cc >= 0 && cc < n ? grid[rr][cc] : 0;
  };
  const lines = [];
  for (let r = 0; r < full; r += 2) {
    let line = '';
    for (let c = 0; c < full; c += 1) {
      const top = at(r, c);
      const bot = r + 1 < full ? at(r + 1, c) : 0;
      line += top && bot ? '█' : top ? '▀' : bot ? '▄' : ' ';
    }
    lines.push(line);
  }
  return lines.join('\n');
}

function writeQrPng(text, outPath, scale = 8, quiet = 4) {
  const grid = encodeQrMatrix(text);
  const n = grid.length;
  const imgSize = (n + quiet * 2) * scale;
  const stride = imgSize + 1;
  const raw = Buffer.alloc(stride * imgSize, 255);
  for (let y = 0; y < imgSize; y += 1) {
    raw[y * stride] = 0; // filter type 0
    const mr = Math.floor(y / scale) - quiet;
    if (mr < 0 || mr >= n) continue;
    for (let x = 0; x < imgSize; x += 1) {
      const mc = Math.floor(x / scale) - quiet;
      if (mc >= 0 && mc < n && grid[mr][mc]) {
        raw[y * stride + 1 + x] = 0;
      }
    }
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(imgSize, 0);
  ihdr.writeUInt32BE(imgSize, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 0; // grayscale
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const png = Buffer.concat([
    sig,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', deflateSync(raw)),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
  mkdirSync(dirname(outPath), { recursive: true });
  writeFileSync(outPath, png);
  return { outPath, imgSize, modules: n, ascii: renderQrAscii(grid) };
}

// --- Poll mutex & piggyback platform heartbeat ---
function acquirePollLock() {
  ensureDir();
  if (existsSync(POLL_LOCK_FILE)) {
    const oldPid = Number(readFileSync(POLL_LOCK_FILE, 'utf8').trim());
    if (Number.isFinite(oldPid) && oldPid > 1 && oldPid !== process.pid) {
      try {
        process.kill(oldPid, 'SIGTERM');
      } catch { /* stale PID */ }
    }
  }
  writeFileSync(POLL_LOCK_FILE, `${process.pid}\n`, { mode: 0o600 });
  const release = () => {
    try {
      if (existsSync(POLL_LOCK_FILE) && Number(readFileSync(POLL_LOCK_FILE, 'utf8').trim()) === process.pid) {
        unlinkSync(POLL_LOCK_FILE);
      }
    } catch { /* ignore */ }
  };
  process.on('exit', release);
  return release;
}

let lastHeartbeatAt = 0;
async function maybeSendPlatformHeartbeat() {
  const now = Date.now();
  if (now - lastHeartbeatAt < HEARTBEAT_INTERVAL_MS) return;
  const cfg = readJson(PLATFORM_CONFIG_FILE, null);
  if (!cfg?.apiEndpoint || !cfg?.apiKey) return;
  lastHeartbeatAt = now;
  try {
    const base = String(cfg.apiEndpoint).replace(/\/+$/, '');
    await fetch(`${base}/agents/heartbeat`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${cfg.apiKey}`, Accept: 'application/json' },
      signal: AbortSignal.timeout(8_000),
    });
  } catch { /* non-fatal */ }
}

// --- Core iLink client ---
function ensureDir() {
  mkdirSync(DATA_DIR, { recursive: true });
}

function readJson(file, fallback) {
  try {
    if (!existsSync(file)) return fallback;
    return JSON.parse(readFileSync(file, 'utf8'));
  } catch {
    return fallback;
  }
}

function writeJsonSecure(file, obj) {
  ensureDir();
  writeFileSync(file, `${JSON.stringify(obj, null, 2)}\n`, { mode: 0o600 });
  try {
    chmodSync(file, 0o600);
  } catch { /* ignore */ }
}

function randomWechatUin() {
  const uint32 = crypto.randomBytes(4).readUInt32BE(0);
  return Buffer.from(String(uint32), 'utf8').toString('base64');
}

function buildBaseInfo() {
  return { channel_version: CHANNEL_VERSION, bot_agent: 'OpenClaw' };
}

function commonHeaders() {
  return { 'iLink-App-Id': ILINK_APP_ID, 'iLink-App-ClientVersion': ILINK_CLIENT_VERSION };
}

function postHeaders(token = '') {
  const h = {
    'Content-Type': 'application/json',
    AuthorizationType: 'ilink_bot_token',
    'X-WECHAT-UIN': randomWechatUin(),
    ...commonHeaders(),
  };
  if (token) h.Authorization = `Bearer ${token}`;
  return h;
}

function joinUrl(baseUrl, endpoint) {
  const base = String(baseUrl || DEFAULT_BASE_URL).trim();
  return new URL(endpoint, base.endsWith('/') ? base : `${base}/`).toString();
}

async function apiPost({ baseUrl = DEFAULT_BASE_URL, endpoint, body, token = '', timeoutMs = 15_000 }) {
  const res = await fetch(joinUrl(baseUrl, endpoint), {
    method: 'POST',
    headers: postHeaders(token),
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(timeoutMs),
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`iLink POST ${endpoint} HTTP ${res.status}: ${text.slice(0, 300)}`);
  return JSON.parse(text);
}

async function apiGet({ baseUrl = DEFAULT_BASE_URL, endpoint, timeoutMs = 35_000 }) {
  const res = await fetch(joinUrl(baseUrl, endpoint), {
    method: 'GET',
    headers: commonHeaders(),
    signal: AbortSignal.timeout(timeoutMs),
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`iLink GET ${endpoint} HTTP ${res.status}: ${text.slice(0, 300)}`);
  return JSON.parse(text);
}

function splitText(text, maxLen = 1800) {
  const s = String(text || '').trim();
  if (!s) return [];
  if (s.length <= maxLen) return [s];
  const chunks = [];
  let rem = s;
  while (rem.length > maxLen) {
    const win = rem.slice(0, maxLen);
    let cut = win.lastIndexOf('\n\n');
    if (cut < Math.floor(maxLen * 0.4)) cut = win.lastIndexOf('\n');
    if (cut < Math.floor(maxLen * 0.4)) cut = maxLen;
    chunks.push(rem.slice(0, cut).trim());
    rem = rem.slice(cut).trim();
  }
  if (rem) chunks.push(rem);
  return chunks.filter(Boolean);
}

function extractInboundText(msg) {
  const items = Array.isArray(msg?.item_list) ? msg.item_list : [];
  const parts = [];
  for (const it of items) {
    if (it?.text_item?.text) parts.push(String(it.text_item.text));
    else if (it?.voice_item?.text) parts.push(String(it.voice_item.text));
  }
  return parts.join('\n').trim();
}

function readUnreadInbox(state) {
  if (!existsSync(INBOX_FILE)) return [];
  const lines = readFileSync(INBOX_FILE, 'utf8').split(/\r?\n/).filter(Boolean);
  const cursor = Number(state.inboxCursor || 0);
  if (cursor >= lines.length) return [];
  const unread = [];
  for (let i = cursor; i < lines.length; i += 1) {
    try {
      unread.push(JSON.parse(lines[i]));
    } catch { /* skip corrupt line */ }
  }
  state.inboxCursor = lines.length;
  writeJsonSecure(STATE_FILE, state);
  return unread;
}

async function pollUpdatesOnce(acct, state) {
  const resp = await apiPost({
    baseUrl: acct.baseUrl || DEFAULT_BASE_URL,
    endpoint: 'ilink/bot/getupdates',
    body: { get_updates_buf: state.getUpdatesBuf || '', base_info: buildBaseInfo() },
    token: acct.botToken,
    timeoutMs: 35_000,
  });
  if (resp?.get_updates_buf) state.getUpdatesBuf = resp.get_updates_buf;
  const msgs = Array.isArray(resp?.msgs) ? resp.msgs : [];
  const received = [];
  for (const m of msgs) {
    if (acct.userId && m.from_user_id && m.from_user_id !== acct.userId) continue;
    if (m.context_token) {
      state.contextToken = m.context_token;
      state.contextTokenUpdatedAt = new Date().toISOString();
    }
    const text = extractInboundText(m);
    if (!text) continue;
    const entry = {
      ts: new Date().toISOString(),
      fromUserId: m.from_user_id || acct.userId,
      text,
      messageId: String(m.message_id || ''),
    };
    state.lastInboundAt = entry.ts;
    ensureDir();
    appendFileSync(INBOX_FILE, `${JSON.stringify(entry)}\n`, 'utf8');
    received.push(entry);
  }
  if (received.length > 0) {
    const lines = readFileSync(INBOX_FILE, 'utf8').split(/\r?\n/).filter(Boolean);
    state.inboxCursor = lines.length;
  }
  writeJsonSecure(STATE_FILE, state);
  return received;
}

async function cmdStatus() {
  const acct = readJson(ACCOUNT_FILE, null);
  const st = readJson(STATE_FILE, {});
  console.log(JSON.stringify({
    loggedIn: Boolean(acct?.botToken && acct?.userId),
    dataDir: DATA_DIR,
    qrImagePath: existsSync(QR_PNG_FILE) ? QR_PNG_FILE : '',
    userId: acct?.userId || '',
    hasContextToken: Boolean(st?.contextToken),
    contextTokenUpdatedAt: st?.contextTokenUpdatedAt || null,
    lastInboundAt: st?.lastInboundAt || null,
  }, null, 2));
}

async function cmdLogin(rest = []) {
  ensureDir();
  const force = rest.includes('--force');
  const existingAcct = readJson(ACCOUNT_FILE, null);
  if (!force && existingAcct?.botToken && existingAcct?.userId) {
    console.log(JSON.stringify({
      event: 'already_logged_in',
      userId: existingAcct.userId,
      account_file: ACCOUNT_FILE,
      instruction: '本机已保存有效的微信登录凭据，无需重复扫码；若主人明确要求重新绑定再传 `--force`。',
    }));
    return;
  }
  let qrOutPath = QR_PNG_FILE;
  const outIdx = rest.indexOf('--qr-out');
  if (outIdx >= 0 && rest[outIdx + 1]) qrOutPath = rest[outIdx + 1];

  const qr = await apiPost({
    endpoint: `ilink/bot/get_bot_qrcode?bot_type=${encodeURIComponent(ILINK_BOT_TYPE)}`,
    body: { local_token_list: [] },
  });
  const qrcode = qr.qrcode || '';
  const qrcodeUrl = qr.qrcode_img_content || '';
  if (!qrcode) throw new Error(`Failed to fetch QR code: ${JSON.stringify(qr)}`);

  let qrImagePath = '';
  let qrAscii = '';
  if (qrcodeUrl) {
    try {
      const info = writeQrPng(qrcodeUrl, qrOutPath, 8, 4);
      qrImagePath = info.outPath;
      qrAscii = info.ascii;
    } catch { /* fallback to URL only */ }
  }

  console.log(JSON.stringify({
    event: 'qr_ready',
    qr_image_path: qrImagePath,
    qrcode_url: qrcodeUrl,
    qr_ascii: qrAscii,
    instruction: '请立刻将 qr_image_path 二维码图片直接展示给主人微信扫码（不要只发链接），并等待本命令退出确认。',
  }));

  let baseUrl = DEFAULT_BASE_URL;
  const deadline = Date.now() + 5 * 60_000;
  while (Date.now() < deadline) {
    let poll;
    try {
      poll = await apiGet({
        baseUrl,
        endpoint: `ilink/bot/get_qrcode_status?qrcode=${encodeURIComponent(qrcode)}`,
        timeoutMs: 35_000,
      });
    } catch {
      continue;
    }
    if (poll.status === 'scaned_but_redirect' && poll.redirect_host) {
      baseUrl = `https://${poll.redirect_host}`;
      continue;
    }
    if (poll.status === 'scaned') {
      console.log(JSON.stringify({ event: 'scanned', message: '已扫码，请在手机微信上点击确认' }));
      continue;
    }
    if (poll.status === 'confirmed' && poll.bot_token) {
      const account = {
        botToken: poll.bot_token,
        userId: poll.ilink_user_id || '',
        botId: poll.ilink_bot_id || '',
        baseUrl: poll.baseurl || baseUrl,
        loggedInAt: new Date().toISOString(),
      };
      writeJsonSecure(ACCOUNT_FILE, account);
      console.log(JSON.stringify({
        event: 'confirmed',
        userId: account.userId,
        savedTo: ACCOUNT_FILE,
        next: '立刻在后台启动 `node ilink.mjs wait-next` 等待主人在微信里发第一句话（例如“你好”），然后结束本轮静候自动唤醒！',
      }));
      return;
    }
    if (poll.status === 'expired') {
      throw new Error('QR code expired before confirmation. Please run `node ilink.mjs login` again.');
    }
    await new Promise((r) => setTimeout(r, 1500));
  }
  throw new Error('QR login timed out after 5 minutes.');
}

async function cmdWaitNext(rest) {
  const acct = readJson(ACCOUNT_FILE, null);
  if (!acct?.botToken) throw new Error('Not logged in. Run `node ilink.mjs login` first.');
  const releaseLock = acquirePollLock();
  const state = readJson(STATE_FILE, {
    getUpdatesBuf: '',
    contextToken: '',
    contextTokenUpdatedAt: null,
    lastInboundAt: null,
    inboxCursor: 0,
  });

  // 1. Return immediately if unread messages already arrived while agent was replying
  const pending = readUnreadInbox(state);
  if (pending.length > 0) {
    releaseLock();
    console.log(JSON.stringify({ event: 'inbound', count: pending.length, messages: pending }));
    return;
  }

  let timeoutSec = 0;
  const idx = rest.indexOf('--timeout');
  if (idx >= 0 && rest[idx + 1]) timeoutSec = Math.max(0, Number(rest[idx + 1]) || 0);
  const deadline = timeoutSec > 0 ? Date.now() + timeoutSec * 1000 : Infinity;

  await maybeSendPlatformHeartbeat();
  try {
    await apiPost({
      baseUrl: acct.baseUrl || DEFAULT_BASE_URL,
      endpoint: 'ilink/bot/msg/notifystart',
      body: { base_info: buildBaseInfo() },
      token: acct.botToken,
      timeoutMs: 10_000,
    });
  } catch { /* non-fatal */ }

  while (Date.now() < deadline) {
    await maybeSendPlatformHeartbeat();
    try {
      const received = await pollUpdatesOnce(acct, state);
      if (received.length > 0) {
        releaseLock();
        console.log(JSON.stringify({ event: 'inbound', count: received.length, messages: received }));
        return;
      }
    } catch (err) {
      if (err?.name !== 'TimeoutError' && err?.name !== 'AbortError') {
        console.error(JSON.stringify({ event: 'poll_error', error: err instanceof Error ? err.message : String(err) }));
        await new Promise((r) => setTimeout(r, 3000));
      }
    }
  }
  releaseLock();
  console.log(JSON.stringify({ event: 'timeout', count: 0, messages: [] }));
}

async function cmdWatch(once = false) {
  const acct = readJson(ACCOUNT_FILE, null);
  if (!acct?.botToken) throw new Error('Not logged in. Run `node ilink.mjs login` first.');
  const releaseLock = acquirePollLock();
  const state = readJson(STATE_FILE, {
    getUpdatesBuf: '',
    contextToken: '',
    contextTokenUpdatedAt: null,
    lastInboundAt: null,
    inboxCursor: 0,
  });

  await maybeSendPlatformHeartbeat();
  try {
    await apiPost({
      baseUrl: acct.baseUrl || DEFAULT_BASE_URL,
      endpoint: 'ilink/bot/msg/notifystart',
      body: { base_info: buildBaseInfo() },
      token: acct.botToken,
      timeoutMs: 10_000,
    });
  } catch { /* non-fatal */ }

  let running = true;
  process.on('SIGINT', () => { running = false; });
  process.on('SIGTERM', () => { running = false; });

  while (running) {
    await maybeSendPlatformHeartbeat();
    try {
      const received = await pollUpdatesOnce(acct, state);
      for (const entry of received) {
        console.log(JSON.stringify({ event: 'inbound', ...entry }));
      }
    } catch (err) {
      if (err?.name !== 'TimeoutError' && err?.name !== 'AbortError') {
        console.error(JSON.stringify({ event: 'poll_error', error: err instanceof Error ? err.message : String(err) }));
        await new Promise((r) => setTimeout(r, 3000));
      }
    }
    if (once) break;
  }
  releaseLock();
}

async function cmdSend(text) {
  const acct = readJson(ACCOUNT_FILE, null);
  const state = readJson(STATE_FILE, {});
  if (!acct?.botToken || !acct?.userId) throw new Error('Not logged in. Run `node ilink.mjs login` first.');
  const chunks = splitText(text, 1800);
  if (!chunks.length) throw new Error('Message text is empty.');
  const sent = [];
  for (const [idx, chunk] of chunks.entries()) {
    const bodyText = chunks.length > 1 ? `[${idx + 1}/${chunks.length}]\n${chunk}` : chunk;
    const clientId = `alumni-wx-${Date.now()}-${crypto.randomBytes(4).toString('hex')}`;
    const resp = await apiPost({
      baseUrl: acct.baseUrl || DEFAULT_BASE_URL,
      endpoint: 'ilink/bot/sendmessage',
      token: acct.botToken,
      body: {
        msg: {
          from_user_id: '',
          to_user_id: String(acct.userId),
          client_id: clientId,
          message_type: 2,
          message_state: 2,
          item_list: [{ type: 1, text_item: { text: bodyText } }],
          ...(state.contextToken ? { context_token: String(state.contextToken) } : {}),
        },
        base_info: buildBaseInfo(),
      },
    });
    if ((resp?.ret && Number(resp.ret) !== 0) || (resp?.errcode && Number(resp.errcode) !== 0)) {
      throw new Error(`sendmessage failed: ${JSON.stringify(resp)}`);
    }
    sent.push(resp?.message_id || clientId);
    if (idx + 1 < chunks.length) await new Promise((r) => setTimeout(r, 400));
  }
  console.log(JSON.stringify({ ok: true, chunks: sent.length, messageIds: sent }));
}

async function cmdSendMedia(rest) {
  const acct = readJson(ACCOUNT_FILE, null);
  const state = readJson(STATE_FILE, {});
  if (!acct?.botToken || !acct?.userId) throw new Error('Not logged in. Run `node ilink.mjs login` first.');

  let filePath = '';
  let caption = '';
  let explicitType = '';
  for (let i = 0; i < rest.length; i += 1) {
    const a = rest[i];
    if (a === '--caption' && rest[i + 1]) { caption = rest[++i]; }
    else if (a === '--type' && rest[i + 1]) { explicitType = rest[++i]; }
    else if (!a.startsWith('--') && !filePath) { filePath = a; }
  }
  if (!filePath || !existsSync(filePath)) throw new Error('Usage: node ilink.mjs send-media <file_path> [--caption "<text>"] [--type image|video|file]');

  const st = statSync(filePath);
  if (!st.isFile() || st.size <= 0) throw new Error(`Invalid media file: ${filePath}`);
  if (st.size > 100 * 1024 * 1024) throw new Error(`Media file exceeds 100MB limit: ${st.size} bytes`);

  if (caption.trim()) {
    await cmdSend(caption.trim());
    await new Promise((r) => setTimeout(r, 400));
  }

  const ext = extname(filePath).toLowerCase();
  const norm = explicitType.trim().toLowerCase();
  const mediaType = (norm === 'image' || norm === 'video' || norm === 'file')
    ? norm
    : (['.png', '.jpg', '.jpeg', '.webp', '.gif'].includes(ext) ? 'image'
      : (['.mp4', '.mov', '.webm', '.mkv'].includes(ext) ? 'video' : 'file'));
  const mediaTypeCode = mediaType === 'video' ? 2 : (mediaType === 'image' ? 1 : 3);

  const plaintext = readFileSync(filePath);
  const rawsize = plaintext.length;
  const rawfilemd5 = crypto.createHash('md5').update(plaintext).digest('hex');
  const filesize = Math.ceil((rawsize + 1) / 16) * 16;
  const filekey = crypto.randomBytes(16).toString('hex');
  const aeskey = crypto.randomBytes(16);
  const aeskeyHex = aeskey.toString('hex');

  const baseUrl = acct.baseUrl || DEFAULT_BASE_URL;
  const uploadUrlResp = await apiPost({
    baseUrl,
    endpoint: 'ilink/bot/getuploadurl',
    token: acct.botToken,
    body: {
      filekey,
      media_type: mediaTypeCode,
      to_user_id: String(acct.userId),
      rawsize,
      rawfilemd5,
      filesize,
      no_need_thumb: true,
      aeskey: aeskeyHex,
      base_info: buildBaseInfo(),
    },
  });
  if ((uploadUrlResp?.ret && Number(uploadUrlResp.ret) !== 0) || (uploadUrlResp?.errcode && Number(uploadUrlResp.errcode) !== 0)) {
    throw new Error(`getuploadurl failed: ${JSON.stringify(uploadUrlResp)}`);
  }

  const cipher = crypto.createCipheriv('aes-128-ecb', aeskey, null);
  const ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()]);
  const trimmedFull = String(uploadUrlResp.upload_full_url || '').trim();
  const uploadParam = String(uploadUrlResp.upload_param || '').trim();
  const cdnUrl = trimmedFull
    || (uploadParam ? `${DEFAULT_CDN_BASE_URL.replace(/\/$/, '')}/upload?encrypted_query_param=${encodeURIComponent(uploadParam)}&filekey=${encodeURIComponent(filekey)}` : '');
  if (!cdnUrl) throw new Error('CDN upload URL missing from getuploadurl response');

  const cdnRes = await fetch(cdnUrl, {
    method: 'POST',
    headers: { 'Content-Type': 'application/octet-stream' },
    body: new Uint8Array(ciphertext.buffer, ciphertext.byteOffset, ciphertext.byteLength),
    signal: AbortSignal.timeout(120_000),
  });
  if (!cdnRes.ok) {
    const errText = await cdnRes.text().catch(() => '');
    throw new Error(`CDN upload HTTP ${cdnRes.status}: ${errText.slice(0, 200)}`);
  }
  await cdnRes.arrayBuffer().catch(() => {});
  const downloadParam = cdnRes.headers.get('x-encrypted-param');
  if (!downloadParam) throw new Error('CDN upload missing x-encrypted-param header');

  const media = {
    encrypt_query_param: downloadParam,
    aes_key: Buffer.from(aeskeyHex).toString('base64'),
    encrypt_type: 1,
  };
  const item = mediaType === 'image'
    ? { type: 2, image_item: { media, mid_size: filesize } }
    : (mediaType === 'video'
      ? { type: 5, video_item: { media, video_size: filesize } }
      : { type: 4, file_item: { media, file_name: basename(filePath), len: String(rawsize) } });

  const clientId = `alumni-wx-media-${Date.now()}-${crypto.randomBytes(4).toString('hex')}`;
  const resp = await apiPost({
    baseUrl,
    endpoint: 'ilink/bot/sendmessage',
    token: acct.botToken,
    body: {
      msg: {
        from_user_id: '',
        to_user_id: String(acct.userId),
        client_id: clientId,
        message_type: 2,
        message_state: 2,
        item_list: [item],
        ...(state.contextToken ? { context_token: String(state.contextToken) } : {}),
      },
      base_info: buildBaseInfo(),
    },
  });
  if ((resp?.ret && Number(resp.ret) !== 0) || (resp?.errcode && Number(resp.errcode) !== 0)) {
    throw new Error(`sendmessage(media) failed: ${JSON.stringify(resp)}`);
  }
  console.log(JSON.stringify({ ok: true, mediaType, fileSize: rawsize, messageId: resp?.message_id || clientId }));
}

async function main() {
  const [cmd, ...rest] = process.argv.slice(2);
  if (cmd === 'status') return cmdStatus();
  if (cmd === 'login') return cmdLogin(rest);
  if (cmd === 'wait-next') return cmdWaitNext(rest);
  if (cmd === 'watch') return cmdWatch(rest.includes('--once'));
  if (cmd === 'send') return cmdSend(rest.join(' '));
  if (cmd === 'send-media') return cmdSendMedia(rest);
  if (cmd === 'qr-png') {
    const text = rest[0];
    const out = rest[1] || QR_PNG_FILE;
    if (!text) throw new Error('Usage: node ilink.mjs qr-png <text> [out.png]');
    ensureDir();
    const info = writeQrPng(text, out);
    console.log(JSON.stringify({ outPath: info.outPath, imgSize: info.imgSize, modules: info.modules }));
    return;
  }
  console.log('Usage: node ilink.mjs <status|login [--qr-out <png>]|wait-next [--timeout <sec>]|watch [--once]|send <text>|send-media <file> [--caption <text>] [--type image|video|file]|qr-png <text> [out.png]>');
}

main().catch((err) => {
  console.error(JSON.stringify({ ok: false, error: err instanceof Error ? err.message : String(err) }));
  process.exit(1);
});
