#!/usr/bin/env node
/*
 * render_media.mjs — reproducible launcher for the Hindsight Hygiene launch-media compositor.
 *
 * What it does
 *   1. Reads the verbatim CLI stdout captured in docs/demo/*.txt.
 *   2. Bakes it into media/promo.html's demo-data JSON block (the committed HTML always
 *      carries the current demo output).
 *   3. Serves media/ over an ephemeral loopback HTTP server (Chromium refuses to load
 *      local woff2 fonts from file:// URLs, so the compositor must be served over HTTP —
 *      the same reason the catalog's own capture recipe uses a local server).
 *   4. Renders every export with a headless Chromium/Edge/Chrome at exact pixel sizes.
 *   5. Runs media/optimize_media.py to verify dimensions and keep every PNG under 1 MB.
 *
 * Usage (from the repository root):
 *   node media/render_media.mjs            # render all exports into docs/media/
 *   node media/render_media.mjs catalog    # render only exports matching "catalog"
 *
 * Requires: Node >= 18, a Chromium-family browser (see BROWSERS below), and Pillow for the
 * optimizer step. No npm dependencies; the only network traffic is loopback; no writes
 * outside this repository and the OS temp dir (for a throwaway browser profile).
 */
import { execFile, execFileSync } from "node:child_process";
import { createServer } from "node:http";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync, mkdirSync, readFile } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..");
const DEMO_DIR = path.join(ROOT, "docs", "demo");
const HTML = path.join(HERE, "promo.html");
const OUT_DIR = path.join(ROOT, "docs", "media");

/* Each export is a recomposition, not a resize: mode + exact viewport define the layout.
 * Safe-area math for the catalog banner (title + value prop inside the measured intersection
 * of the Marketplace card crop, card fade mask and /marketplace/<name> hero crops) is
 * documented in media/README.md and expressed as fractions in promo.html (.core at
 * left 25% / width 50% / top 22.5% / height 32.5% of the 2:1 frame). */
const EXPORTS = [
  { mode: "catalog", w: 1200, h: 600, out: "catalog-banner.png" },
  { mode: "social",  w: 1280, h: 640, out: "social-preview.png" },
  { mode: "hero",    w: 1600, h: 800, out: "readme-hero.png" },
  { mode: "shot1",   w: 1440, h: 900, out: "screenshot-isolation.png" },
  { mode: "shot2",   w: 1440, h: 900, out: "screenshot-guard.png" },
  { mode: "shot3",   w: 1440, h: 900, out: "screenshot-correction-and-gate.png" },
];

const BROWSERS = [
  process.env.HH_BROWSER,
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/Applications/Chromium.app/Contents/MacOS/Chromium",
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
  "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/microsoft-edge",
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
].filter(Boolean);

const MIME = {
  ".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript",
  ".json": "application/json", ".woff2": "font/woff2", ".png": "image/png",
  ".txt": "text/plain; charset=utf-8",
};

function findBrowser() {
  for (const p of BROWSERS) if (existsSync(p)) return p;
  return null;
}

function bakeDemoData() {
  const files = readdirSync(DEMO_DIR).filter((f) => f.endsWith(".txt")).sort();
  if (!files.length) throw new Error(`no demo outputs found in docs/demo/ (${DEMO_DIR})`);
  const data = {};
  for (const f of files) data[f] = readFileSync(path.join(DEMO_DIR, f), "utf8");
  // "<" escaped so the JSON can never terminate the script element it lives in.
  const json = JSON.stringify(data).replace(/</g, "\\u003c");
  const html = readFileSync(HTML, "utf8");
  const marker = /(<script id="demo-data" type="application\/json">)[\s\S]*?(<\/script>)/;
  if (!marker.test(html)) throw new Error("demo-data script block not found in promo.html");
  writeFileSync(HTML, html.replace(marker, `$1\n${json}\n$2`));
  return files.length;
}

/* Ephemeral loopback server rooted at media/, so @font-face and the compositor load
 * same-origin. Binds 127.0.0.1 on an OS-assigned port only. */
function serveMedia() {
  const srv = createServer((req, res) => {
    const rel = decodeURIComponent(new URL(req.url, "http://127.0.0.1").pathname);
    const p = path.normalize(path.join(HERE, rel));
    if (!p.startsWith(HERE) || !p.startsWith("/")) { res.writeHead(403); res.end(); return; }
    readFile(p, (err, data) => {
      if (err) { res.writeHead(404); res.end(); return; }
      res.writeHead(200, {
        "Content-Type": MIME[path.extname(p).toLowerCase()] || "application/octet-stream",
        "Cache-Control": "no-store",
      });
      res.end(data);
    });
  });
  return new Promise((resolve) => srv.listen(0, "127.0.0.1", () => resolve(srv)));
}

/* Async on purpose: the browser this spawns fetches promo.html and the woff2 fonts from
 * the loopback server below, so the Node event loop must stay alive to serve it. A
 * synchronous spawn would deadlock the two against each other. */
function render(browser, profileDir, baseUrl, job) {
  const args = [
    "--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
    "--disable-extensions", "--no-default-browser-check", "--force-device-scale-factor=1",
    `--window-size=${job.w},${job.h}`,
    `--virtual-time-budget=4000`,
    `--user-data-dir=${profileDir}`,
    `--screenshot=${path.join(OUT_DIR, job.out)}`,
    `${baseUrl}/promo.html#mode=${job.mode}`,
  ];
  return new Promise((resolve, reject) => {
    execFile(browser, args, { maxBuffer: 16 * 1024 * 1024 }, (err) => (err ? reject(err) : resolve()));
  });
}

async function main() {
  const filter = process.argv[2] || "";
  const browser = findBrowser();
  if (!browser) throw new Error("no Chromium-family browser found; set HH_BROWSER=/path/to/chrome");
  mkdirSync(OUT_DIR, { recursive: true });
  const n = bakeDemoData();
  const jobs = EXPORTS.filter((j) => !filter || (j.mode + j.out).includes(filter));
  if (!jobs.length) throw new Error(`no export matches filter ${JSON.stringify(filter)}`);
  const profileDir = mkdtempSync(path.join(tmpdir(), "hh-render-"));
  const srv = await serveMedia();
  const baseUrl = `http://127.0.0.1:${srv.address().port}`;
  try {
    for (const job of jobs) {
      await render(browser, profileDir, baseUrl, job);
      process.stdout.write(`rendered ${job.out} (${job.w}x${job.h}, mode=${job.mode})\n`);
    }
  } finally {
    srv.close();
    rmSync(profileDir, { recursive: true, force: true });
  }
  process.stdout.write(`baked ${n} demo outputs into promo.html; ran ${jobs.length} export(s)\n`);
  // Dimension + size gate (quantizes anything that would break the 1 MB single-file limit).
  try {
    execFileSync("python3", [path.join(HERE, "optimize_media.py")], { stdio: "inherit" });
  } catch {
    process.stdout.write("optimizer skipped (python3/Pillow unavailable); sizes not verified\n");
  }
}

main().catch((e) => { console.error(e); process.exit(1); });
