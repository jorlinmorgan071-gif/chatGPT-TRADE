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
/** Kill the whole child process group (see smoke.mjs killTree). */
function killTree(child, sig = "SIGTERM") {
  try {
    process.kill(-child.pid, sig);
  } catch {
    try {
      child.kill(sig);
    } catch {
      /* already gone */
    }
  }
}
function start(name, command, args, env, cwd) {
  const child = spawn(command, args, { cwd, env: { ...process.env, ...env }, stdio: ["ignore", "pipe", "pipe"], detached: true });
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
  perfBrowser = browser;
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

  // -- Mission 07 §5: route/interaction timings ------------------------ //
  console.log("6/9  measuring route navigation cost (click → landmark)…");
  const routes = [
    { link: "Conversation", landmark: () => page.getByRole("button", { name: "+ New" }).first() },
    { link: "Market", landmark: () => page.getByRole("img", { name: /candlestick chart/i }) },
    { link: "Research", landmark: () => page.getByText(/Prepare the screenshot/i) },
    { link: "Paper", landmark: () => page.getByText("SIMULATED · PAPER").first() },
    { link: "Memory", landmark: () => page.getByText(/memor/i).first() },
    { link: "System", landmark: () => page.getByText(/readiness/i).first() },
  ];
  for (const r of routes) {
    const t0 = Date.now();
    await page.getByRole("link", { name: r.link, exact: true }).click();
    await r.landmark().waitFor({ timeout: 20_000 });
    console.log(`      route ${r.link}: ${Date.now() - t0} ms`);
  }
  // Back to market for the memory measurement (workstation loaded).
  await page.getByRole("link", { name: "Market", exact: true }).click();
  await page.getByRole("img", { name: /candlestick chart/i }).waitFor({ timeout: 30_000 });

  // -- Mission 07 §5: memory use --------------------------------------- //
  console.log("7/9  measuring JS heap after the loaded workstation…");
  const heap = await page.evaluate(() => {
    const m = performance.memory;
    return m
      ? {
          usedMB: (m.usedJSHeapSize / 1048576).toFixed(1),
          totalMB: (m.totalJSHeapSize / 1048576).toFixed(1),
          limitMB: (m.jsHeapSizeLimit / 1048576).toFixed(0),
        }
      : null;
  });
  if (heap) {
    console.log(
      `      JS heap: used ${heap.usedMB} MB · allocated ${heap.totalMB} MB (limit ${heap.limitMB} MB) — no leak claim, one sample after loaded market + pan + 6 routes`,
    );
  } else {
    console.log("      JS heap: performance.memory unavailable in this browser");
  }

  // -- Mission 07 §5: upload cost (real files API round-trip) ---------- //
  console.log("8/9  measuring chart-upload round-trip (files API)…");
  const filesProbe = await fetch(`${BACKEND_URL}/api/v1/files`, {
    headers: { Authorization: `Bearer ${key.token}` },
  }).then((res) => res.status);
  if (filesProbe === 200) {
    // A real PNG (1x1 transparent) — the cost measured is the platform's
    // signed intake round-trip, not image generation.
    const png = Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
      "base64",
    );
    const form = new FormData();
    form.append("file", new Blob([png], { type: "image/png" }), "perf.png");
    const t0 = Date.now();
    const up = await fetch(`${BACKEND_URL}/api/v1/files`, {
      method: "POST",
      headers: { Authorization: `Bearer ${key.token}` },
      body: form,
    });
    const upMs = Date.now() - t0;
    const upJson = await up.json();
    console.log(
      `      upload round-trip: ${upMs} ms -> ${up.status} ${upJson.file_id ?? "(no id)"} · the UI has no progress bar by design (single multipart POST; no verified workflow needs one)`,
    );
  } else {
    console.log(
      `      files API not served on this build (probe -> ${filesProbe}) — upload cost not measurable here`,
    );
  }

  // -- Mission 07 §5: SSE behaviour (time-to-first event) -------------- //
  console.log("9/9  measuring SSE time-to-first event (when the build serves it)…");
  const sseProbe = await fetch(`${BACKEND_URL}/api/v1/market/stream?instrument=BTCUSDT`)
    .then((res) => res.status)
    .catch(() => 0);
  if (sseProbe === 401 || sseProbe === 200) {
    const t0 = Date.now();
    let firstEventMs = null;
    let firstHeartbeatMs = null;
    const controller = new AbortController();
    const res = await fetch(`${BACKEND_URL}/api/v1/market/stream?instrument=BTCUSDT&timeframe=1m`, {
      headers: { Authorization: `Bearer ${key.token}` },
      signal: controller.signal,
    });
    if (res.ok && res.body) {
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      const deadline = Date.now() + 30_000;
      let buf = "";
      while (Date.now() < deadline && (firstEventMs === null || firstHeartbeatMs === null)) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        if (firstEventMs === null && buf.includes('"type"')) firstEventMs = Date.now() - t0;
        if (firstHeartbeatMs === null && buf.includes(": heartbeat")) firstHeartbeatMs = Date.now() - t0;
        if (firstEventMs !== null && buf.includes("\n\n") && buf.split("\n\n").length > 3) break;
      }
      controller.abort();
    }
    console.log(
      `      SSE: first data event ${firstEventMs !== null ? `${firstEventMs} ms` : "not observed in 30 s"} · heartbeat comment observed: ${firstHeartbeatMs !== null ? `yes (${firstHeartbeatMs} ms)` : "not within the window"} · reconnect policy is unit-tested (capped backoff 1s→15s, stale after 20 s)`,
    );
  } else {
    console.log(
      `      SSE endpoint not served on this build (probe -> ${sseProbe}) — stream timing not measurable here (reconnect behaviour is unit-tested)`,
    );
  }

  await browser.close();
  for (const child of children) killTree(child, "SIGKILL");
  mirror.close();
  rmSync(dbDir, { recursive: true, force: true });

  console.log("PERF MEASUREMENTS COMPLETE (production build, real backend, real browser)");
  process.exit(0);
}

let perfBrowser = null;
main()
  .catch((err) => {
    console.error("perf run crashed:", err);
    process.exitCode = 1;
  })
  .finally(() => {
    // Close the browser on EVERY exit path — a crashed run must never
    // leak a chromium process (observed: memory pressure killed an
    // unrelated parallel E2E run's dev server).
    (async () => {
      try {
        await perfBrowser?.close();
      } catch {
        /* already closed */
      }
      for (const child of children) killTree(child, "SIGKILL");
      setTimeout(() => process.exit(process.exitCode ?? 0), 500);
    })();
  });
