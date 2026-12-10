#!/usr/bin/env node
/**
 * dydl.mjs — 抖音视频落盘工具（独立实现，零 npm 依赖）
 *
 * 运行时：Node.js >= 22（依赖内置 fetch 与 WebSocket）
 *
 * 用法：
 *   node dydl.mjs "<抖音分享文本或链接>"
 *   node dydl.mjs --out <目录> --timeout <毫秒> [--headed] "<分享文本>"
 *
 * 输出契约：stdout 恒为一段 JSON；进度与诊断信息走 stderr。
 * 退出码：0 = 成功落盘；1 = 执行失败；2 = 解析成功但未写出文件。
 *
 * 环境变量：
 *   DYDL_BROWSER_PATH   指定 Chrome/Edge 可执行文件
 *   DYDL_HEADED=1       有头模式（排查用）
 *   DYDL_FFMPEG_PATH    指定 ffmpeg（仅 DASH 合流时用到）
 *
 * 合规边界：仅支持单个视频、个人学习研究用途。不去水印、不绕过
 * 「禁止下载」权限、不做批量采集、不提供对外服务。
 */
import { spawn, spawnSync } from "node:child_process";
import { createWriteStream, existsSync, statSync } from "node:fs";
import { mkdir, mkdtemp, rm, unlink } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, join, resolve } from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

/* ------------------------------------------------------------------ 常量 */

const UA_DESKTOP =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
  "(KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36";
const UA_MOBILE =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 18_3 like Mac OS X) AppleWebKit/605.1.15 " +
  "(KHTML, like Gecko) Version/18.3 Mobile/15E148 Safari/604.1";

const HOST_RE = /(^|\.)douyin\.com$/i;
const PROGRESSIVE_RATIOS = ["1080p", "720p"]; // 先要高清，被拒再降档
const BROWSER_CANDIDATES = [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
];

/* ------------------------------------------------------------------ 基础工具 */

const note = (msg) => process.stderr.write(`[dydl] ${msg}\n`);

function finish(payload, code) {
  process.stdout.write(JSON.stringify(payload, null, 2) + "\n");
  if (code) process.exitCode = code;
}

const asObj = (v) => (v && typeof v === "object" && !Array.isArray(v) ? v : null);
const asStr = (v) => (typeof v === "string" ? v.trim() : "");
const asNum = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

function deepGet(obj, keys) {
  let cur = obj;
  for (const k of keys) {
    cur = asObj(cur)?.[k];
  }
  return cur;
}

/** 深度遍历，找出第一个匹配正则的字符串（用于在任意结构里捞 CDN 地址）。 */
function deepFind(node, re, seen = new WeakSet()) {
  if (typeof node === "string") return re.test(node) ? node : null;
  if (!node || typeof node !== "object" || seen.has(node)) return null;
  seen.add(node);
  for (const v of Array.isArray(node) ? node : Object.values(node)) {
    const hit = deepFind(v, re, seen);
    if (hit) return hit;
  }
  return null;
}

function clip(text, max = 140) {
  const s = String(text ?? "").replace(/\s+/g, " ").trim();
  return s.length <= max ? s : s.slice(0, max) + "…";
}

/** Windows 安全文件名。 */
function safeName(input) {
  const s = String(input ?? "")
    .replace(/[<>:"/\\|?*\u0000-\u001F]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 100);
  return s || "douyin-video";
}

/* ------------------------------------------------------------------ 输入解析 */

/** 从整段分享口令里抽出全部抖音链接（按出现顺序）。 */
function pickLinks(text) {
  const raw = String(text ?? "").match(/https?:\/\/[^\s，。！？、；：）】》”'"']+/gi) ?? [];
  const seen = new Set();
  for (const candidate of raw) {
    const cleaned = candidate.replace(/[)\]}>,'";:!.？?！，。）】》"'’”]+$/g, "");
    try {
      const u = new URL(cleaned);
      if (u.protocol.startsWith("http") && HOST_RE.test(u.hostname)) {
        seen.add(u.toString());
      }
    } catch {
      /* 不是合法 URL，跳过 */
    }
  }
  return [...seen];
}

/** 从长链/分享页链接里抠视频 ID。 */
function videoIdOf(url) {
  return url.match(/\/video\/(\d+)/)?.[1] ?? url.match(/\/share\/video\/(\d+)/)?.[1] ?? null;
}

/** 分享口令兜底元信息（接口全挂时至少标题不为空）。 */
function fallbackMeta(text) {
  const noUrl = String(text ?? "").replace(/https?:\/\/\S+/gi, " ").replace(/\s+/g, " ").trim();
  const bracket = noUrl.match(/【([^】]{2,80})】/)?.[1]?.trim();
  const head = bracket || noUrl.split(/[#。！？!?]/)[0]?.trim() || "抖音视频";
  return { title: head, description: noUrl };
}

/* ------------------------------------------------------------------ HTTP 层 */

/** 逐跳跟 302，返回最终 URL 与整条跳转链。 */
async function followRedirects(startUrl, maxHops = 10) {
  let url = startUrl;
  const chain = [];
  for (let i = 0; i < maxHops; i++) {
    const res = await fetch(url, {
      method: "GET",
      redirect: "manual",
      headers: { accept: "text/html,*/*;q=0.8", "user-agent": UA_MOBILE },
    });
    const loc = res.headers.get("location");
    chain.push({ url, status: res.status, loc });
    if (![301, 302, 303, 307, 308].includes(res.status)) return { finalUrl: url, chain };
    if (!loc) throw new Error(`跳转缺少 location：${clip(url, 80)}`);
    url = new URL(loc, url).toString();
  }
  throw new Error(`跳转次数超过 ${maxHops}`);
}

async function fetchPageText(url, ua = UA_MOBILE) {
  const res = await fetch(url, {
    redirect: "follow",
    headers: { accept: "text/html,*/*;q=0.8", "user-agent": ua },
  });
  if (!res.ok) throw new Error(`页面请求失败 HTTP ${res.status}`);
  return res.text();
}

/** 抠出页面里内嵌的 window._ROUTER_DATA JSON。 */
function routerDataOf(html) {
  const marker = "window._ROUTER_DATA = ";
  const at = html.indexOf(marker);
  if (at === -1) throw new Error("页面无 _ROUTER_DATA");
  const tail = html.slice(at + marker.length);
  const end = tail.indexOf("</script>");
  if (end === -1) throw new Error("_ROUTER_DATA 脚本块不完整");
  return JSON.parse(tail.slice(0, end).trim());
}

/* ------------------------------------------------------------------ 通路 A：移动端分享页静默解析 */

/** 不启浏览器，直接解析移动端分享页 SSR 数据。零成本，命中率随平台风控波动。 */
async function silentParse(shareUrl) {
  const { finalUrl, chain } = await followRedirects(shareUrl);
  const id =
    videoIdOf(finalUrl) ||
    chain.map((h) => videoIdOf(h.loc ?? "")).find(Boolean);
  if (!id) throw new Error("短链未能还原出视频 ID");

  const page = `https://www.iesdouyin.com/share/video/${id}/?from_ssr=1`;
  const router = routerDataOf(await fetchPageText(page));
  const items = deepGet(router, ["loaderData"])?.["video_(id)/page"]?.videoInfoRes?.item_list;
  const item = Array.isArray(items) ? asObj(items[0]) : null;
  const uri = asStr(deepGet(item, ["video", "play_addr", "uri"]));
  if (!item || !uri) throw new Error("分享页 SSR 数据里没有可用的播放地址");
  return { item, videoId: id, videoUri: uri, finalUrl: page, source: "mobile-ssr" };
}

/* ------------------------------------------------------------------ 通路 B：浏览器 CDP 抓取 */

/** 极简 CDP 会话：只实现「发命令 + 收事件」，不做通用化。 */
class Cdp {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.seq = 0;
    this.calls = new Map();
    this.handlers = new Set();
    this.opened = new Promise((ok, fail) => {
      this.ws.addEventListener("open", () => ok());
      this.ws.addEventListener("error", () => fail(new Error("CDP WebSocket 连接失败")));
    });
    this.ws.addEventListener("message", (ev) => {
      let msg;
      try {
        msg = JSON.parse(typeof ev.data === "string" ? ev.data : String(ev.data));
      } catch {
        return;
      }
      if (msg.id && this.calls.has(msg.id)) {
        const { ok, fail } = this.calls.get(msg.id);
        this.calls.delete(msg.id);
        msg.error ? fail(new Error(JSON.stringify(msg.error))) : ok(msg.result);
        return;
      }
      if (msg.method) for (const fn of this.handlers) fn(msg);
    });
  }
  cmd(method, params = {}, sessionId) {
    const id = ++this.seq;
    const body = { id, method, params };
    if (sessionId) body.sessionId = sessionId;
    this.ws.send(JSON.stringify(body));
    return new Promise((ok, fail) => this.calls.set(id, { ok, fail }));
  }
  onMessage(fn) {
    this.handlers.add(fn);
  }
  close() {
    try {
      this.ws.close();
    } catch {
      /* 已关闭 */
    }
  }
}

function findBrowser() {
  const envPath = process.env.DYDL_BROWSER_PATH?.trim();
  if (envPath && existsSync(envPath)) return envPath;
  return BROWSER_CANDIDATES.find((p) => existsSync(p)) ?? null;
}

async function waitDebugPort(port, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (res.ok) return await res.json();
    } catch {
      /* 端口未就绪，轮询 */
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error("浏览器调试端口未就绪");
}

/** 深度搜aweme_detail（SSR 兜底用）。 */
function digAweme(node, seen = new WeakSet()) {
  if (!node || typeof node !== "object" || seen.has(node)) return null;
  seen.add(node);
  if (node.aweme_id && asObj(node.video)) return node;
  for (const key of ["aweme_detail", "awemeDetail"]) {
    const c = asObj(node[key]);
    if (c?.aweme_id && asObj(c.video)) return c;
  }
  for (const v of Object.values(node)) {
    const hit = digAweme(v, seen);
    if (hit) return hit;
  }
  return null;
}

/**
 * 启动无头 Chrome，打开视频页，监听页面自己发出的
 * /aweme/v1/web/aweme/detail/ 接口响应并读取其 JSON。
 * 不注入脚本、不模拟登录、不绕过任何权限校验。
 */
async function browserParse(pageUrl, { headed = false, timeoutMs = 45000 } = {}) {
  const exe = findBrowser();
  if (!exe) {
    throw new Error(
      "未找到 Chrome/Edge。请安装其一，或通过 DYDL_BROWSER_PATH 指定可执行文件路径。",
    );
  }

  const profile = await mkdtemp(join(tmpdir(), "dydl-"));
  const port = 9200 + Math.floor(Math.random() * 700);
  const proc = spawn(
    exe,
    [
      headed ? "--headless=false" : "--headless=new",
      `--remote-debugging-port=${port}`,
      `--user-data-dir=${profile}`,
      "--remote-allow-origins=*",
      "--no-first-run",
      "--no-default-browser-check",
      "--disable-gpu",
      "--disable-sync",
      "--disable-background-networking",
      "--mute-audio",
      "--window-size=1366,768",
      "about:blank",
    ],
    { stdio: "ignore", windowsHide: true },
  );

  const grab = { detail: null, mediaUrls: [] };
  let cdp = null;
  let targetId = null;
  let sessionId = null;

  try {
    const info = await waitDebugPort(port, 30000);
    cdp = new Cdp(info.webSocketDebuggerUrl);
    await cdp.opened;

    ({ targetId } = await cdp.cmd("Target.createTarget", { url: "about:blank" }));
    ({ sessionId } = await cdp.cmd("Target.attachToTarget", { targetId, flatten: true }));

    cdp.onMessage(async (msg) => {
      if (msg.sessionId !== sessionId || msg.method !== "Network.responseReceived") return;
      const { requestId } = msg.params;
      const { url } = msg.params.response;

      if (url.includes("/aweme/v1/web/aweme/detail/") && !grab.detail) {
        try {
          const body = await cdp.cmd("Network.getResponseBody", { requestId }, sessionId);
          const detail = asObj(JSON.parse(body.body)?.aweme_detail);
          if (detail?.video) {
            grab.detail = detail;
            note("已截获详情接口响应。");
          }
        } catch {
          /* 详情请求可能被重试/中断，忽略单次失败 */
        }
      }
      // 顺手记下媒体 CDN 地址，作为 DASH 兜底素材
      if (/douyinvod\.com/.test(url) && /media-(video|audio)/i.test(url)) {
        grab.mediaUrls.push(url);
      }
    });

    await cdp.cmd("Network.enable", {
      maxResourceBufferSize: 256 * 1024 * 1024,
      maxTotalBufferSize: 512 * 1024 * 1024,
    }, sessionId);
    await cdp.cmd("Page.enable", {}, sessionId);
    await cdp.cmd("Page.navigate", { url: pageUrl }, sessionId);

    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline && !grab.detail) {
      await new Promise((r) => setTimeout(r, 400));
    }

    // 兜底：详情接口没截到时，看页面 SSR 全局变量里有没有
    if (!grab.detail) {
      try {
        const ev = await cdp.cmd("Runtime.evaluate", {
          expression:
            "JSON.stringify((window.SSR_RENDER_DATA && window.SSR_RENDER_DATA.app) || null)",
          returnByValue: true,
        }, sessionId);
        if (ev.result?.value && ev.result.value !== "null") {
          grab.detail = digAweme(JSON.parse(ev.result.value));
        }
      } catch {
        /* 兜底失败走统一报错 */
      }
    }

    if (!grab.detail) {
      throw new Error(
        "页面未返回视频数据：可能是链接失效、页面结构变更或触发了访问限制（可试 --headed 观察页面）。",
      );
    }

    let landing = pageUrl;
    try {
      const ev = await cdp.cmd("Runtime.evaluate", {
        expression: "location.href",
        returnByValue: true,
      }, sessionId);
      landing = ev.result?.value || pageUrl;
    } catch {
      /* 保留原链接 */
    }

    return { item: grab.detail, finalUrl: landing, grab, source: "browser-cdp" };
  } finally {
    if (cdp && targetId) {
      try {
        await cdp.cmd("Target.closeTarget", { targetId });
      } catch {
        /* 目标可能已自行关闭 */
      }
    }
    cdp?.close();
    proc.kill();
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  }
}

/* ------------------------------------------------------------------ 下载层 */

/**
 * 渐进式单文件通道：play_addr.uri → aweme/v1/play 老接口 → 302 到带音轨的 MP4。
 * 按 PROGRESSIVE_RATIOS 顺序升/降档尝试。
 */
async function progressiveUrls(videoUri) {
  const urls = [];
  for (const ratio of PROGRESSIVE_RATIOS) {
    const u = new URL("https://aweme.snssdk.com/aweme/v1/play/");
    u.searchParams.set("video_id", videoUri);
    u.searchParams.set("ratio", ratio);
    u.searchParams.set("line", "0");
    try {
      const res = await fetch(u, {
        method: "GET",
        redirect: "manual",
        headers: {
          accept: "*/*",
          range: "bytes=0-0",
          referer: "https://www.iesdouyin.com/",
          "user-agent": UA_MOBILE,
        },
      });
      const loc = res.headers.get("location");
      if (loc) urls.push(new URL(loc, u).toString());
    } catch {
      /* 该档位不可用，试下一档 */
    }
  }
  return urls;
}

/** 带进度与单次重试的流式下载。 */
async function download(url, outPath, referer = "https://www.douyin.com/") {
  const attempt = async () => {
    const res = await fetch(url, {
      redirect: "follow",
      headers: { accept: "*/*", referer, "user-agent": UA_DESKTOP },
    });
    if (!res.ok || !res.body) {
      throw new Error(`HTTP ${res.status} ${res.statusText}`);
    }
    let got = 0;
    let lastNote = 0;
    const source = Readable.fromWeb(res.body);
    source.on("data", (chunk) => {
      got += chunk.length;
      if (got - lastNote > 4 * 1024 * 1024) {
        lastNote = got;
        note(`已下载 ${(got / 1024 / 1024).toFixed(1)} MB`);
      }
    });
    await pipeline(source, createWriteStream(outPath));
  };
  try {
    await attempt();
  } catch (err) {
    note(`下载中断（${clip(err.message)}），重试一次…`);
    await new Promise((r) => setTimeout(r, 1500));
    await attempt();
  }
}

let cachedFfmpegBin = undefined;
function ffmpegBin() {
  if (cachedFfmpegBin !== undefined) return cachedFfmpegBin;
  const envBin = process.env.DYDL_FFMPEG_PATH?.trim();
  if (envBin) {
    cachedFfmpegBin = envBin;
    return cachedFfmpegBin;
  }
  try {
    const res = spawnSync("ffmpeg", ["-version"], { stdio: "ignore", windowsHide: true });
    if (res.status === 0) {
      cachedFfmpegBin = "ffmpeg";
      return cachedFfmpegBin;
    }
  } catch {
    /* PATH 中未检测到 ffmpeg */
  }
  cachedFfmpegBin = null;
  return null;
}

function mergeTracks(videoPart, audioPart, outPath) {
  const bin = ffmpegBin() ?? "ffmpeg";
  return new Promise((ok, fail) => {
    const child = spawn(bin, ["-y", "-i", videoPart, "-i", audioPart, "-c", "copy", outPath], {
      stdio: "ignore",
      windowsHide: true,
    });
    child.on("exit", (code) => (code === 0 ? ok() : fail(new Error(`ffmpeg 退出码 ${code}`))));
    child.on("error", (err) => fail(err));
  });
}

/** 从 aweme 详情里整理出全部候选下载通道。 */
function channelsOf(item, grab) {
  const video = asObj(item.video) ?? {};
  const list = (addr) =>
    (Array.isArray(addr?.url_list) ? addr.url_list : []).find((u) => typeof u === "string" && u.startsWith("http")) ?? null;

  return {
    // 1) 渐进式单文件（需要 play_addr.uri，由调用方单独处理）
    videoUri: asStr(video.play_addr?.uri),
    // 2) 官方下载地址（带水印）
    downloadAddr: list(video.download_addr) || list(video.download_suffix_logo_addr),
    // 3) DASH 分离流（视频轨无音轨，需合流）
    dashVideo:
      list(video.play_addr_h264) ||
      list(video.play_addr) ||
      grab?.mediaUrls?.filter((u) => /media-video/i.test(u)).at(-1) ||
      null,
    dashAudio:
      deepFind(video.bit_rate, /(media-audio|mime_type=audio)/i) ||
      grab?.mediaUrls?.filter((u) => /media-audio/i.test(u)).at(-1) ||
      null,
  };
}

/**
 * 落盘，通道优先级：
 *   1. progressive-single-file  play_addr.uri 换带音轨 MP4（无需 ffmpeg）
 *   2. download-addr            官方下载地址（带水印）
 *   3. dash-merged              DASH 双流 + ffmpeg 合流
 *   4. dash-parts-only          只有分离流且无 ffmpeg，仅落轨道（ok=false）
 */
async function saveVideo({ item, videoUri, grab, outDir }) {
  const stem = safeName(asStr(item.item_title) || asStr(item.desc) || asStr(item.aweme_id));
  const base = join(outDir, `${stem}-${asStr(item.aweme_id) || Date.now()}`);
  const target = `${base}.mp4`;
  const ch = channelsOf(item, grab);

  // 通道 1
  const uri = videoUri || ch.videoUri;
  if (uri) {
    for (const mediaUrl of await progressiveUrls(uri)) {
      try {
        await download(mediaUrl, target, "https://www.iesdouyin.com/");
        return { savedPath: target, strategy: "progressive-single-file" };
      } catch (err) {
        note(`单文件通道失败：${clip(err.message)}`);
      }
    }
  }

  // 通道 2
  if (ch.downloadAddr) {
    try {
      await download(ch.downloadAddr, target);
      return { savedPath: target, strategy: "download-addr" };
    } catch (err) {
      note(`download_addr 通道失败：${clip(err.message)}`);
    }
  }

  // 通道 3 / 4
  if (ch.dashVideo && ch.dashAudio) {
    const vPart = `${base}.video.mp4`;
    const aPart = `${base}.audio.m4a`;
    await download(ch.dashVideo, vPart);
    await download(ch.dashAudio, aPart);
    if (ffmpegBin()) {
      try {
        await mergeTracks(vPart, aPart, target);
        await Promise.allSettled([unlink(vPart), unlink(aPart)]);
        return { savedPath: target, strategy: "dash-merged" };
      } catch (err) {
        note(`合流失败：${clip(err.message)}`);
      }
    }
    return { savedPath: null, strategy: "dash-parts-only" };
  }

  return { savedPath: null, strategy: null };
}

/* ------------------------------------------------------------------ 入口 */

const HELP = [
  "用法：node dydl.mjs [--out <目录>] [--timeout <毫秒>] [--headed] \"<抖音分享文本或链接>\"",
  "",
  "  --out <目录>      落盘目录，默认 ./downloads/douyin",
  "  --timeout <毫秒>  浏览器抓取等待上限，默认 45000",
  "  --headed          有头模式启动浏览器（排查用）",
  "  -h, --help        显示帮助",
  "",
  "支持一次传入多条链接（逐条下载）；不支持按作者/话题批量抓取。",
].join("\n");

function parseArgs(argv) {
  const rest = [];
  let outDir;
  let timeoutMs = 45000;
  let headed = process.env.DYDL_HEADED === "1";

  for (let i = 0; i < argv.length; i++) {
    const t = argv[i];
    if (t === "-h" || t === "--help") return { help: true };
    if (t === "--headed") {
      headed = true;
    } else if (t === "--out") {
      outDir = argv[++i];
      if (!outDir) throw new Error("--out 后需要跟目录路径");
    } else if (t.startsWith("--out=")) {
      outDir = t.slice(6);
    } else if (t === "--timeout") {
      timeoutMs = Number(argv[++i]);
      if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) throw new Error("--timeout 需要正整数毫秒值");
    } else {
      rest.push(t);
    }
  }
  return { outDir, timeoutMs, headed, input: rest.join(" ").trim() };
}

const durText = (ms) =>
  asNum(ms) == null ? null : `${Math.floor(ms / 60000)}分${Math.round((ms % 60000) / 1000)}秒`;

/** 处理单条链接：解析（A→B 降级）→ 落盘，返回结构化结果（不抛出）。 */
async function processOne(link, outDir, args, meta) {
  const warnings = [];
  let parsed = null;

  // 通路 A：移动端分享页静默解析
  try {
    parsed = await silentParse(link);
    note("通路 A（移动端 SSR）解析成功。");
  } catch (errA) {
    warnings.push(`静默解析未走通：${clip(errA.message, 160)}`);
    note(`通路 A 失败：${clip(errA.message)}`);
    // 通路 B：浏览器 CDP
    try {
      parsed = await browserParse(link, args);
      warnings.push("已回退到浏览器抓取模式完成解析。");
      note("通路 B（浏览器 CDP）解析成功。");
    } catch (errB) {
      return {
        ok: false,
        link,
        error: `两条解析通路均失败。通路 A：${clip(errA.message, 160)}；通路 B：${clip(errB.message, 200)}`,
        warnings,
      };
    }
  }

  const item = parsed.item;
  const awemeId = asStr(item.aweme_id) || videoIdOf(parsed.finalUrl) || "";
  const title = asStr(item.item_title) || asStr(item.desc) || meta.title || awemeId;
  const author = asStr(item.author?.nickname) || asStr(item.author?.uid) || "未知作者";
  const description = asStr(item.desc) || meta.description;
  const durationMs = asNum(item.video?.duration);
  const stats = asObj(item.statistics) ?? {};
  const statistics = {
    likes: asNum(stats.digg_count),
    comments: asNum(stats.comment_count),
    shares: asNum(stats.share_count),
    collects: asNum(stats.collect_count),
    plays: asNum(stats.play_count),
  };
  const createTime = asNum(item.create_time);
  const baseInfo = {
    link, title, author, awemeId, description, durationMs,
    durationText: durText(durationMs), createTime, statistics,
  };

  let saved = null;
  try {
    saved = await saveVideo({
      item,
      videoUri: parsed.videoUri ?? null,
      grab: parsed.grab ?? null,
      outDir,
    });
  } catch (err) {
    return { ...baseInfo, ok: false, error: `地址已解析但下载失败：${clip(err.message, 240)}`, warnings };
  }

  const { savedPath, strategy } = saved;
  if (!savedPath && strategy === "dash-parts-only") {
    warnings.push("仅有 DASH 分离流且未检测到 ffmpeg，只落下了音视频轨道文件。安装 ffmpeg 后重试可合成 MP4。");
  }
  const size = savedPath && existsSync(savedPath) ? statSync(savedPath).size : null;

  return {
    ...baseInfo,
    ok: Boolean(savedPath),
    savedPath,
    fileName: savedPath ? basename(savedPath) : null,
    fileSizeBytes: size,
    fileSizeMB: asNum(size) == null ? null : Number((size / 1024 / 1024).toFixed(2)),
    strategy,
    source: parsed.source,
    finalUrl: parsed.finalUrl,
    warnings,
  };
}

async function main() {
  if (typeof WebSocket !== "function") {
    finish({ ok: false, error: "需要 Node.js >= 22（内置 WebSocket）。" }, 1);
    return;
  }

  let args;
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (err) {
    finish({ ok: false, error: err.message }, 1);
    return;
  }
  if (args.help) {
    process.stdout.write(HELP + "\n");
    return;
  }
  if (!args.input) {
    process.stderr.write(HELP + "\n");
    process.exitCode = 1;
    return;
  }

  const links = pickLinks(args.input);
  if (links.length === 0) {
    finish({ ok: false, error: "输入中未找到抖音链接（支持 v.douyin.com 短链与 www.douyin.com 视频页）。" }, 1);
    return;
  }

  const outDir = resolve(process.cwd(), args.outDir ?? "downloads/douyin");
  await mkdir(outDir, { recursive: true });
  const meta = fallbackMeta(args.input);

  // 逐条下载（用户主动贴出的多条链接，非按作者/话题的规模化抓取）
  const results = [];
  for (let i = 0; i < links.length; i++) {
    if (links.length > 1) note(`开始处理第 ${i + 1}/${links.length} 条：${links[i]}`);
    results.push(await processOne(links[i], outDir, args, meta));
  }

  // 单链接：保持原有扁平输出结构
  if (links.length === 1) {
    const r = results[0];
    finish(r, r.ok ? 0 : r.error && !r.title ? 1 : 2);
    return;
  }

  // 多链接：汇总输出
  const succeeded = results.filter((r) => r.ok).length;
  finish(
    {
      ok: succeeded > 0,
      total: links.length,
      succeeded,
      failed: links.length - succeeded,
      results,
      warnings: succeeded < links.length ? ["部分链接未成功，详见 results 内各条目的 error/warnings。"] : [],
    },
    succeeded === links.length ? 0 : succeeded > 0 ? 2 : 1,
  );
}

main().catch((err) => {
  finish({ ok: false, error: err instanceof Error ? err.message : String(err), warnings: [] }, 1);
});
