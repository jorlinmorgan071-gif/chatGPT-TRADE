/**
 * Offline-shell E2E (Mission 05 §5) — PRODUCTION build, served by
 * `vite preview`, driven with a real browser:
 *
 *  1. the app loads ONLINE: the service worker registers, the shell caches;
 *  2. the context goes OFFLINE and the page reloads;
 *  3. the app shell still renders (login screen — session restore fails
 *     honestly) with the offline banner stating what works and what doesn't;
 *  4. an API request offline FAILS (never a cached private response —
 *     the service worker must not cache /api);
 *  5. the manifest + icons are served (installability basics).
 *
 * Run: node e2e/offline.mjs   (builds first; needs no backend)
 */
import { spawn } from "node:child_process";
import { setTimeout as sleep } from "node:timers/promises";
import path from "node:path";
import { chromium } from "playwright";

const FRONTEND_DIR = path.resolve(import.meta.dirname, "..");
const PORT = 5288;
const URL = `http://127.0.0.1:${PORT}`;

const children = [];
function start(name, command, args, cwd) {
  const child = spawn(command, args, { cwd, stdio: ["ignore", "pipe", "pipe"] });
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

const failures = [];
const check = (label, fn) =>
  fn().then(
    () => console.log(`      ✓ ${label}`),
    (err) => {
      failures.push(label);
      console.error(`      ✗ ${label}\n        ${String(err).slice(0, 300)}`);
    },
  );

async function main() {
  console.log("1/5  building the production bundle…");
  start("build", "npx", ["vite", "build"], FRONTEND_DIR);
  await new Promise((resolve, reject) => {
    const build = children[0];
    build.on("exit", (code) => (code === 0 ? resolve() : reject(new Error(`vite build exited ${code}`))));
  });

  console.log("2/5  serving the production build (vite preview)…");
  start("preview", "npx", ["vite", "preview", "--host", "127.0.0.1", "--port", String(PORT), "--strictPort"], FRONTEND_DIR);
  await waitReady(URL);

  console.log("3/5  installability basics…");
  await check("manifest is served with icons", async () => {
    const res = await fetch(`${URL}/manifest.webmanifest`);
    if (!res.ok) throw new Error(`manifest -> ${res.status}`);
    const manifest = await res.json();
    if (!manifest.icons?.length) throw new Error("manifest has no icons");
    for (const icon of manifest.icons) {
      const r = await fetch(`${URL}${icon.src}`);
      if (!r.ok) throw new Error(`icon ${icon.src} -> ${r.status}`);
    }
  });
  await check("service worker file is served", async () => {
    const res = await fetch(`${URL}/sw.js`);
    if (!res.ok) throw new Error(`sw.js -> ${res.status}`);
    const body = await res.text();
    if (!/NEVER|api/.test(body)) throw new Error("sw.js does not mention the api exclusion");
  });

  console.log("4/5  online pass — the shell installs…");
  const browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  await page.goto(URL);
  await check("app renders online (login screen)", () =>
    page.getByLabel("API key").waitFor({ timeout: 20_000 }));
  await check("service worker becomes active", async () => {
    await page.waitForFunction(
      () => navigator.serviceWorker.controller !== null,
      undefined,
      { timeout: 20_000 },
    );
  });

  console.log("5/5  offline pass — the shell survives, private data does not…");
  await context.setOffline(true);
  await page.reload();
  await check("app shell renders OFFLINE (cached shell)", () =>
    page.getByLabel("API key").waitFor({ timeout: 20_000 }));
  await check("offline banner states what works and what does not", async () => {
    await page.getByText("Offline", { exact: true }).waitFor({ timeout: 10_000 });
    await page.getByText(/nothing private is served/i).waitFor();
  });
  await check("an API call offline FAILS — never a cached private response", async () => {
    const result = await page.evaluate(async () => {
      try {
        const res = await fetch("/api/v1/tools");
        return `unexpected response: ${res.status}`;
      } catch (err) {
        return `failed as it must: ${String(err).slice(0, 80)}`;
      }
    });
    if (!result.startsWith("failed as it must")) throw new Error(result);
  });

  await browser.close();
  for (const child of children) child.kill("SIGKILL");

  if (failures.length > 0) {
    console.error(`OFFLINE E2E FAILED — ${failures.length} step(s) failed`);
    process.exit(1);
  }
  console.log("OFFLINE E2E PASSED — installable shell, honest offline state, zero private caching");
  process.exit(0);
}

main()
  .catch((err) => {
    console.error("offline run crashed:", err);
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
