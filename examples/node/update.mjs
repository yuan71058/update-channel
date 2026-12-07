#!/usr/bin/env node
// GitHub Release 自动更新示例（Node 18+ / 浏览器外的 JS）
//
// 用法：
//   node update.mjs check  --current 1.0.0
//   node update.mjs update --current 1.0.0 --out ./downloads --platform win-x64
//
// 零依赖，只用 Node 内置模块。

import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream, existsSync, mkdirSync, renameSync, rmSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { Readable } from 'node:stream';

// ---------- 配置 ----------
const REPO = 'yuan71058/update-channel';
const MIRRORS = [
  'https://ghgo.de5.net',
  'https://gh-proxy.com',
  'https://www.gh-proxy.cn/github',
  'https://fastgit.cc',
  'https://gh.07150721.xyz',
  'https://gh.nxnow.top',
];
const MANIFEST_URLS = [
  `https://ghgo.de5.net/raw.githubusercontent.com/${REPO}/main/latest.json`,
  `https://gh-proxy.com/raw.githubusercontent.com/${REPO}/main/latest.json`,
  `https://www.gh-proxy.cn/github/raw.githubusercontent.com/${REPO}/main/latest.json`,
  `https://raw.githubusercontent.com/${REPO}/main/latest.json`,
  `https://ghgo.de5.net/github.com/${REPO}/releases/latest/download/latest.json`,
  `https://github.com/${REPO}/releases/latest/download/latest.json`,
];

// ---------- 工具 ----------
function candidates(rawUrl, preferMirror = true) {
  const hostPath = rawUrl.replace(/^https?:\/\//, '');
  const mirrorUrls = [];
  for (const m of MIRRORS) {
    const base = m.replace(/\/+$/, '');
    if (!base) continue;
    mirrorUrls.push(`${base}/${rawUrl}`, `${base}/${hostPath}`); // A 形 + B 形
  }
  return [...new Set(preferMirror ? [...mirrorUrls, rawUrl] : [rawUrl, ...mirrorUrls])];
}

function versionParts(v = '') {
  return String(v).replace(/^[vV]/, '').split(/[.\-+]/).slice(0, 4)
    .map((s) => Number.parseInt(s, 10) || 0)
    .concat([0, 0, 0, 0]).slice(0, 4);
}

function isNewer(remote, local) {
  const a = versionParts(remote);
  const b = versionParts(local);
  for (let i = 0; i < 4; i += 1) if (a[i] !== b[i]) return a[i] > b[i];
  return false;
}

async function fetchManifest() {
  const errors = [];
  const urls = process.env.UPDATE_MANIFEST_URLS
    ? process.env.UPDATE_MANIFEST_URLS.split(',').map((s) => s.trim()).filter(Boolean)
    : MANIFEST_URLS;
  for (const u of urls) {
    for (const cand of candidates(u)) {
      const sep = cand.includes('?') ? '&' : '?';
      const url = cand.includes('raw.githubusercontent.com') ? `${cand}${sep}t=${Date.now()}` : cand;
      try {
        const res = await fetch(url, { signal: AbortSignal.timeout(15000) });
        if (!res.ok) { errors.push(`${url} -> ${res.status}`); continue; }
        const json = await res.json();
        return { manifest: json, source: url };
      } catch (e) {
        errors.push(`${url} -> ${e.message}`);
      }
    }
  }
  throw new Error(`所有清单地址都失败:\n  ${errors.join('\n  ')}`);
}

function fileSha256(path) {
  return new Promise((resolve, reject) => {
    const h = createHash('sha256');
    createReadStream(path)
      .on('data', (d) => h.update(d))
      .on('end', () => resolve(h.digest('hex').toUpperCase()))
      .on('error', reject);
  });
}

// 支持断点续传：已有 .part 就从它的长度往后要
async function downloadOne(url, partPath, expectSize) {
  let have = existsSync(partPath) ? statSync(partPath).size : 0;
  if (expectSize && have === expectSize) return;
  if (expectSize && have > expectSize) { rmSync(partPath, { force: true }); have = 0; }

  const headers = { Range: have > 0 ? `bytes=${have}-` : undefined };
  if (!headers.Range) delete headers.Range;
  const res = await fetch(url, { headers });
  if (!res.ok && res.status !== 206) throw new Error(`HTTP ${res.status}`);
  const append = have > 0 && res.status === 206;
  if (have > 0 && !append) have = 0; // 服务端不认 Range

  const file = createWriteStream(partPath, append ? { flags: 'a' } : { flags: 'w' });
  await pipeline(Readable.fromWeb(res.body), file);
}

async function download(asset, outDir) {
  mkdirSync(outDir, { recursive: true });
  const dest = join(outDir, asset.name);
  const part = `${dest}.part`;

  if (existsSync(dest) && (await fileSha256(dest)) === asset.sha256.toUpperCase()) {
    return { path: dest, source: 'local-cache' };
  }

  const errors = [];
  for (const url of candidates(asset.url)) {
    for (let attempt = 1; attempt <= 2; attempt += 1) {
      try {
        await downloadOne(url, part, asset.size);
        const got = await fileSha256(part);
        if (got !== asset.sha256.toUpperCase()) {
          rmSync(part, { force: true });
          throw new Error(`sha256 不匹配 (got ${got.slice(0, 12)})`);
        }
        renameSync(part, dest);
        return { path: dest, source: url };
      } catch (e) {
        errors.push(`${url} -> ${e.message}`);
      }
    }
  }
  throw new Error(`下载失败:\n  ${errors.join('\n  ')}`);
}

// ---------- main ----------
async function main() {
  const [action = 'check', ...rest] = process.argv.slice(2);
  const args = Object.fromEntries(rest.reduce((acc, cur, i, arr) => {
    if (cur.startsWith('--')) acc.push([cur.slice(2), arr[i + 1]]);
    return acc;
  }, []));
  const current = args.current ?? '0.0.0';
  const outDir = args.out ?? './downloads';

  const { manifest, source } = await fetchManifest();
  process.stderr.write(`[manifest] ${source} (v${manifest.version})\n`);

  if (!isNewer(manifest.version, current)) {
    console.log(JSON.stringify({ status: 'up_to_date', current, latest: manifest.version }));
    return;
  }
  if (action === 'check') {
    console.log(JSON.stringify({ status: 'update_available', current, latest: manifest.version, notes: manifest.notes }));
    return;
  }

  const asset = args.platform
    ? manifest.assets.find((a) => `${a.platform} ${a.name}`.toLowerCase().includes(args.platform.toLowerCase()))
      ?? manifest.assets[0]
    : manifest.assets[0];
  if (!asset) throw new Error('清单里没有 assets');

  const { path, source: used } = await download(asset, outDir);
  console.log(JSON.stringify({ status: 'downloaded', version: manifest.version, file: path, size: asset.size, source: used }));
}

main().catch((e) => {
  console.log(JSON.stringify({ status: 'failed', error: e.message }));
  process.exit(1);
});
