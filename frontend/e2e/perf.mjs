/**
 * Performance measurements (Mission 05 §7) — production bundle, real
 * platform backend (mirror-backed market data, the smoke-harness pattern),
 * real browser. Reports:
 *
 *   - bundle sizes (JS/CSS, raw + gzip) from the production build
 *   - First Contentful Paint + Largest Contentful Paint on first load
 *     (login) and on the market workstation (authenticated)
 *   - chart interaction cost: keyboard-pan frame times sampled over ~1 s
 *
 * Optimisation claims in the report cite these numbers only.
 *
 * Run: node e2e/perf.mjs
 */
import { spawn } from "node:child_process";
import { readdirSync, statSync, readFileSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { createServer } from "node:http";
import { gzipSync } from "node:zlib";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const REPO_ROOT = path.resolve(import.meta.dirname, "..", "..");
const FRONTEND_DIR = path.resolve(import.meta.dirname, "..");
const BACKEND_DIR = process.env.E2E_BACKEND_DIR ?? REPO_ROOT;
const BACKEND_PYTHON = process.env.E2E_PYTHON ?? "python";
const BACKEND_PORT = 8873;
const FRONTEND_PORT = 5299;
const BACKEND_URL = `http://127.0.0.1:${BACKEND_PORT}`;
const FRONTEND_URL = `http://127.0.0.1:${FRONTEND_PORT}`;

const BOOTSTRAP_TOKEN = "perf-bootstrap-" + Math.random().toString(36).slice(2);

const children = [];
function start(name, command, args, env, cwd) {
  const child = spawn(command, args, { cwd, env: { ...process.env, ...env }, stdio: ["ignore", "pipe", "pipe"] });
  child.stdout.on("data", (d) => process.env.E2E_VERBOSE && console.log(`[${name}] ${d}`));
  child.stderr.on("data", (d) => process.env.E2E_VERBOSE && console.error(`[${name}] ${d}`));
  children.push(child);
  return child;
}

async function waitReady(url, timeoutMs = 60_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      /* not up yet */
    }
    await sleep(250);
  }
  throw new Error(`not ready: ${url}`);
}

function startMirror() {
  const server = createServer((req, res) => {
    const url = new URL(req.url, "http://mirror.local");
    const send = (status, body) => {
      res.writeHead(status, { "Content-Type": "application/json" });
      res.end(JSON.stringify(body));
    };
    if (url.pathname === "/api/v3/time") return send(200, { serverTime: Date.now() });
    if (url.pathname === "/api/v3/ticker/bookTicker")
      return send(200, { symbol: "BTCUSDT", bidPrice: "60000", askPrice: "60010" });
    if (url.pathname === "/api/v3/klines") {
      const limit = Math.min(Number(url.searchParams.get("limit") ?? 100), 1000);
      const step = 3_600_000;
      const lastOpen = Date.now() - step / 2;
      const rows = [];
      for (let i = 0; i < limit; i++) {
        const openMs = lastOpen - (limit - 1 - i) * step;
        const close = 60000 + i * 40;
        rows.push([openMs, String(close - 20), String(close + 30), String(close - 50), String(close), "10", openMs + step - 1, "1", "1", "1", "1", "0"]);
      }
      return send(200, rows);
    }
    return send(404, { error: "no route" });
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

function measureBundle() {
  const assets = readdirSync(path.join(FRONTEND_DIR, "dist", "assets"));
  const sizes = { js: 0, css: 0, jsGzip: 0, cssGzip: 0 };
  for (const name of assets) {
    const p = path.join(FRONTEND_DIR, "dist", "assets", name);
    const raw = statSync(p).size;
    const gz = gzipSync(readFileSync(p)).length;
    if (name.endsWith(".js")) { sizes.js += raw; sizes.jsGzip += gz; }
    if (name.endsWith(".css")) { sizes.css += raw; sizes.cssGzip += gz; }
  }
  return sizes;
}

async function paintMetrics(page) {
  return page.evaluate(
    () =>
      new Promise((resolve) => {
        const paint = performance.getEntriesByType("paint");
        const fcp = paint.find((p) => p.name === "first-contentful-paint")?.startTime ?? null;
        let lcp = null;
        try {
          const po = new PerformanceObserver((list) => {
            const entries = list.getEntries();
            if (entries.length > 0) lcp = entries[entries.length - 1].startTime;
          });
          po.observe({ type: "largest-contentful-paint", buffered: true });
          setTimeout(() => { po.disconnect(); resolve({ fcp, lcp }); }, 600);
        } catch {
          resolve({ fcp, lcp });
        }
      }),
  );
}

async function main() {
  console.log("1/5  building the production bundle…");
  await new Promise((resolve, reject) => {
    const build = start("build", "npx", ["vite", "build"], {}, FRONTEND_DIR);
    build.on("exit", (code) => (code === 0 ? resolve() : reject(new Error(`vite build exited ${code}`))));
  });
  const bundle = measureBundle();
  console.log(`      bundle: JS ${bundle.js / 1024} → ${(bundle.jsGzip / 1024).toFixed(1)} kB gz · CSS ${bundle.css / 1024} → ${(bundle.cssGzip / 1024).toFixed(1)} kB gz`);

  console.log("2/5  booting the platform (mirror-backed)…");
  const dbDir = path.join(tmpdir(), `morgaen-perf-${Date.now()}`);
  mkdirSync(dbDir, { recursive: true });
  const mirror = await startMirror();
  const mirrorPort = mirror.address().port;
  start("backend", BACKEND_PYTHON, ["-m", "uvicorn", "moneypulator.app:create_app", "--factory", "--port", String(BACKEND_PORT)], {
    MONEYPULATOR_DATABASE_URL: `sqlite:///${path.join(dbDir, "perf.db")}`,
    MONEYPULATOR_BOOTSTRAP_ADMIN_TOKEN: BOOTSTRAP_TOKEN,
    MONEYPULATOR_LOG_LEVEL: "warning",
    MONEYPULATOR_MARKET_DATA_PROVIDER: "binance",
    MONEYPULATOR_MARKET_DATA_BASE_URL: `http://127.0.0.1:${mirrorPort}`,
  }, BACKEND_DIR);
  await waitReady(`${BACKEND_URL}/health/live`);

  const user = await (await fetch(`${BACKEND_URL}/api/v1/users`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${BOOTSTRAP_TOKEN}` },
    body: JSON.stringify({ username: "perf_user", role: "user" }),
  })).json();
  const key = await (await fetch(`${BACKEND_URL}/api/v1/auth/api-keys`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${BOOTSTRAP_TOKEN}` },
    body: JSON.stringify({ user_id: user.id, label: "perf" }),
  })).json();

  console.log("3/5  serving the production build…");
  start("preview", "npx", ["vite", "preview", "--host", "127.0.0.1", "--port", String(FRONTEND_PORT), "--strictPort"], { MONEYPULATOR_API_URL: BACKEND_URL }, FRONTEND_DIR);
  await waitReady(FRONTEND_URL);

  console.log("4/5  measuring paint metrics…");
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  await page.goto(FRONTEND_URL);
  await page.getByLabel("API key").waitFor({ timeout: 20_000 });
  const loginPaint = await paintMetrics(page);
  console.log(`      first load (login): FCP ${loginPaint.fcp?.toFixed(0)} ms · LCP ${loginPaint.lcp?.toFixed(0)} ms`);

  await page.getByLabel("API key").fill(key.token);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("navigation", { name: "Main navigation" }).waitFor();
  await page.getByRole("link", { name: "Market" }).click();
  await page.getByRole("img", { name: /candlestick chart/i }).waitFor({ timeout: 30_000 });
  await sleep(800);
  const marketPaint = await paintMetrics(page);
  console.log(`      market workstation: FCP ${marketPaint.fcp?.toFixed(0)} ms · LCP ${marketPaint.lcp?.toFixed(0)} ms`);

  console.log("5/5  measuring chart interaction cost (keyboard pan)…");
  if (process.env.E2E_VERBOSE) {
    await page.screenshot({ path: "/tmp/perf-debug-market.png" });
    console.log("market body sample:", (await page.locator("body").textContent())?.slice(0, 400));
  }
  const panStats = await page.evaluate(async () => {
    const chart = document.querySelector('[role="img"][aria-label*="candlestick"]');
    if (!chart) throw new Error("chart canvas not found");
    chart.focus();
    const frames = [];
    let sampling = true;
    const tick = (t) => { frames.push(t); if (sampling) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
    for (let i = 0; i < 20; i++) {
      chart.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
      await new Promise((r) => setTimeout(r, 40));
    }
    sampling = false;
    await new Promise((r) => setTimeout(r, 100));
    const deltas = frames.slice(1).map((t, i) => t - frames[i]).filter((d) => d > 0);
    deltas.sort((a, b) => a - b);
    const pct = (p) => deltas[Math.min(deltas.length - 1, Math.floor((p / 100) * deltas.length))];
    return {
      samples: deltas.length,
      medianMs: pct(50),
      p95Ms: pct(95),
      worstMs: deltas[deltas.length - 1],
    };
  });
  console.log(`      chart pan frames: median ${panStats.medianMs?.toFixed(1)} ms · p95 ${panStats.p95Ms?.toFixed(1)} ms · worst ${panStats.worstMs?.toFixed(1)} ms (${panStats.samples} frames)`);

  await browser.close();
  for (const child of children) child.kill("SIGKILL");
  mirror.close();
  rmSync(dbDir, { recursive: true, force: true });

  console.log("PERF MEASUREMENTS COMPLETE (production build, real backend, real browser)");
  process.exit(0);
}

main()
  .catch((err) => {
    console.error("perf run crashed:", err);
    process.exitCode = 1;
  })
  .finally(() => {
    for (const child of children) {
      try {
        child.kill("SIGKILL");
      } catch {
        /* already gone */
      }
    }
    setTimeout(() => process.exit(process.exitCode ?? 0), 500);
  });
