#!/usr/bin/env node
// GitHub Release 自动更新示例（Node 18+ / 浏览器外的 JS）
//
// 用法：
//   node update.mjs check  --current 1.0.0
//   node update.mjs update --current 1.0.0 --out ./downloads --platform win-x64 --variant zh-dir
//
// 零依赖，只用 Node 内置模块。

import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream, existsSync, mkdirSync, renameSync, rmSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { Readable } from 'node:stream';

// ---------- 配置 ----------
const REPO = 'yuan71058/update-channel';
// ghgo.de5.net 为默认加速镜像，永远第一个尝试；其余按顺序回退。
const MIRRORS = [
  'https://ghgo.de5.net',
  'https://ghproxy.felicity.land',
  'https://xsadwsd.kdns.fr',
  'https://gh-proxy.com',
  'https://www.gh-proxy.cn/github',
  'https://fastgit.cc',
  'https://gh.07150721.xyz',
  'https://gh.nxnow.top',
  'https://ghproxy.icu',
  'https://pull.525301.xyz',
  'https://ghproxy.net',
];
// 只写规范化地址（raw + Release 回退），镜像由 candidates 统一套一次。
// Gitee raw（如 https://gitee.com/<owner>/<repo>/raw/main/latest.json）也可直接加入，不会被套镜像。
const MANIFEST_URLS = [
  `https://raw.githubusercontent.com/${REPO}/main/latest.json`,
  `https://github.com/${REPO}/releases/latest/download/latest.json`,
];

const GITHUB_HOSTS = new Set([
  'github.com',
  'raw.githubusercontent.com',
  'objects.githubusercontent.com',
  'codeload.github.com',
]);

// ---------- 工具 ----------
function isGitHubUrl(rawUrl) {
  try {
    return GITHUB_HOSTS.has(new URL(rawUrl).hostname.toLowerCase());
  } catch {
    return false;
  }
}

function candidates(rawUrl, preferMirror = true) {
  const url = String(rawUrl || '').trim();
  if (!url) return [];
  if (!isGitHubUrl(url)) return [url]; // 非 GitHub 地址原样请求，不套镜像
  const hostPath = url.replace(/^https?:\/\//, '');
  const mirrorUrls = [];
  for (const m of MIRRORS) {
    const base = String(m || '').trim().replace(/\/+$/, '');
    if (!base || url.startsWith(`${base}/`)) continue;
    mirrorUrls.push(`${base}/${url}`, `${base}/${hostPath}`); // A 形 + B 形
  }
  return [...new Set(preferMirror ? [...mirrorUrls, url] : [url, ...mirrorUrls])];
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

function shouldUpdate(manifest, current, force = false) {
  if (force || isNewer(manifest.version, current)) return true;
  return manifest.allowDowngrade === true
    && versionParts(manifest.version).join('.') !== versionParts(current).join('.');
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
        if (!json || !json.version) { errors.push(`${url} -> 清单缺少 version`); continue; }
        return { manifest: json, source: url };
      } catch (e) {
        errors.push(`${url} -> ${e.message}`);
      }
    }
  }
  throw new Error(`所有清单地址都失败:\n  ${errors.join('\n  ')}`);
}

// ---------- 资产解析与选择 ----------
const SHA256_RE = /^[0-9a-fA-F]{64}$/;
const PLATFORM_ALIASES = {
  windows: 'win', win64: 'win-x64', win32: 'win-x86',
  amd64: 'x64', 'x86-64': 'x64', x86_64: 'x64',
  aarch64: 'arm64', darwin: 'mac', macos: 'mac', osx: 'mac',
};

function normalizePlatform(p) {
  const s = String(p || '').trim().toLowerCase().replace(/[_\s]+/g, '-');
  return s.split('-').filter(Boolean).map((t) => PLATFORM_ALIASES[t] || t).join('-');
}

function normalizeName(n) {
  return String(n || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
}

function parseAsset(asset) {
  if (!asset || typeof asset !== 'object') throw new Error('资产条目不是对象');
  const name = String(asset.name || '').trim();
  const url = String(asset.url || '').trim();
  const sha = String(asset.sha256 || '').trim();
  if (!name) throw new Error('资产缺少 name');
  if (!/^https?:\/\//.test(url)) throw new Error(`资产 ${name} 的 url 非法`);
  if (!SHA256_RE.test(sha)) throw new Error(`资产 ${name} 的 sha256 缺失或格式非法（必须为 64 位十六进制）`);
  let size = 0;
  if (asset.size !== undefined && asset.size !== null && asset.size !== '') {
    size = Number(asset.size);
    if (!Number.isInteger(size) || size <= 0) throw new Error(`资产 ${name} 的 size 非法`);
  }
  return {
    ...asset,
    name,
    url,
    sha256: sha.toUpperCase(),
    platform: String(asset.platform || '').trim(),
    variant: String(asset.variant || '').trim(),
    size,
  };
}

function pickAsset(manifest, platform, variant) {
  const raw = Array.isArray(manifest.assets) ? manifest.assets : [];
  if (raw.length === 0) throw new Error('清单里没有 assets');
  let assets = raw.map(parseAsset);

  if (variant) {
    const want = String(variant).trim().toLowerCase();
    assets = assets.filter((a) => a.variant.toLowerCase() === want);
    if (assets.length === 0) throw new Error(`没有 variant=${variant} 的资产`);
  }
  if (platform) {
    const want = normalizePlatform(platform);
    let chosen = assets.filter((a) => normalizePlatform(a.platform) === want);
    if (chosen.length === 0) chosen = assets.filter((a) => normalizeName(a.name).includes(want));
    if (chosen.length === 0) chosen = assets.filter((a) => normalizePlatform(a.platform) === 'any');
    if (chosen.length === 0) throw new Error(`没有匹配 platform=${platform} 的资产`);
    assets = chosen;
  }
  if (assets.length > 1) {
    throw new Error(`有 ${assets.length} 个资产并列匹配（${assets.map((a) => a.name).join(', ')}），请用 --platform/--variant 明确指定`);
  }
  return assets[0];
}

function fileSha256(path) {
  return new Promise((resolve, reject) => {
    const h = createHash('sha256');
    createReadStream(path)
      .on('data', (d) => h.update(d))
      .on('error', reject)
      .on('end', () => resolve(h.digest('hex').toUpperCase()));
  });
}

// 支持断点续传：已有 .part 就从它的长度往后要
async function downloadOne(url, partPath, expectSize) {
  let have = existsSync(partPath) ? statSync(partPath).size : 0;
  if (expectSize && have === expectSize) return;
  if (expectSize && have > expectSize) { rmSync(partPath, { force: true }); have = 0; }

  const headers = {};
  if (have > 0) headers.Range = `bytes=${have}-`;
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

  if (existsSync(dest)
      && (!asset.size || statSync(dest).size === asset.size)
      && (await fileSha256(dest)) === asset.sha256) {
    return { path: dest, source: 'local-cache' };
  }

  const errors = [];
  for (const url of candidates(asset.url)) {
    for (let attempt = 1; attempt <= 2; attempt += 1) {
      try {
        await downloadOne(url, part, asset.size);
        if (asset.size && statSync(part).size !== asset.size) {
          const got = statSync(part).size;
          rmSync(part, { force: true });
          throw new Error(`大小不匹配: 期望 ${asset.size}，实际 ${got}`);
        }
        const got = await fileSha256(part);
        if (got !== asset.sha256) {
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
  const force = 'force' in args || rest.includes('--force');

  const { manifest, source } = await fetchManifest();
  process.stderr.write(`[manifest] ${source} (v${manifest.version})\n`);

  if (!shouldUpdate(manifest, current, force)) {
    console.log(JSON.stringify({ status: 'up_to_date', current, latest: manifest.version }));
    return;
  }
  if (action === 'check') {
    console.log(JSON.stringify({ status: 'update_available', current, latest: manifest.version, notes: manifest.notes }));
    return;
  }

  const asset = pickAsset(manifest, args.platform, args.variant);
  const { path, source: used } = await download(asset, outDir);
  const out = { status: 'downloaded', version: manifest.version, file: path, size: asset.size, source: used };
  if (asset.variant) out.variant = asset.variant;
  console.log(JSON.stringify(out));
}

main().catch((e) => {
  console.log(JSON.stringify({ status: 'failed', error: e.message }));
  process.exit(1);
});