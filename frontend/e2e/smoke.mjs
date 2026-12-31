/**
 * MORGÆN E2E smoke path — runs the workstation against the REAL platform
 * backend (FastAPI + SQLite, real migrations, real auth, real workflows).
 *
 * What it proves (and nothing more):
 *  1. Boot the platform (uvicorn) with a bootstrap admin token.
 *  2. Create a user and mint an API key through the real admin API.
 *  3. Sign in through the real UI (api key -> session exchange).
 *  4. Create a conversation through the real API from the UI.
 *  5. Run a research mission from the UI (real research_question workflow,
 *     deterministic math executed server-side) and render its real result.
 *  6. Reload the page and verify the persisted history restores.
 *  7. Sign out (server-side session revocation) and land on the login screen.
 *
 * Usage:  npm run e2e     (from frontend/)
 * Needs:  the backend importable (pip install -e ".[dev]" in the repo root)
 *         and playwright's chromium installed (npx playwright install chromium).
 */

import { spawn } from "node:child_process";
import { mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { chromium } from "playwright";

const REPO_ROOT = path.resolve(import.meta.dirname, "..", "..");
const BACKEND_PORT = 8871;
const FRONTEND_PORT = 5199;
const BACKEND_URL = `http://127.0.0.1:${BACKEND_PORT}`;
const FRONTEND_URL = `http://127.0.0.1:${FRONTEND_PORT}`;
const SHOT_DIR = path.join(tmpdir(), "morgaen-e2e-shots");

const BOOTSTRAP_TOKEN =
  "e2e-bootstrap-" + Math.random().toString(36).slice(2) + "-not-a-real-secret";

/** Child processes to tear down no matter how the run ends. */
const children = [];
function start(name, command, args, env, cwd) {
  const child = spawn(command, args, {
    cwd,
    env: { ...process.env, ...env },
    stdio: ["ignore", "pipe", "pipe"],
  });
  child.stdout.on("data", (d) => process.env.E2E_VERBOSE && console.log(`[${name}] ${d}`));
  child.stderr.on("data", (d) => process.env.E2E_VERBOSE && console.error(`[${name}] ${d}`));
  children.push(child);
  return child;
}

async function waitReady(url, timeoutMs = 30_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`service not ready in ${timeoutMs}ms: ${url}`);
}

async function api(method, p, body, token) {
  const res = await fetch(`${BACKEND_URL}/api/v1${p}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  const json = text ? JSON.parse(text) : null;
  if (!res.ok) {
    throw new Error(`${method} ${p} -> ${res.status}: ${text}`);
  }
  return json;
}

function shot(page, name) {
  return page.screenshot({ path: path.join(SHOT_DIR, `${name}.png`), fullPage: false });
}

async function main() {
  mkdirSync(SHOT_DIR, { recursive: true });
  const dbDir = path.join(tmpdir(), `morgaen-e2e-${Date.now()}`);
  mkdirSync(dbDir, { recursive: true });
  const dbUrl = `sqlite:///${path.join(dbDir, "e2e.db")}`;

  console.log("1/7  booting platform backend…");
  start(
    "backend",
    "python",
    ["-m", "uvicorn", "moneypulator.app:create_app", "--factory", "--port", String(BACKEND_PORT)],
    {
      MONEYPULATOR_DATABASE_URL: dbUrl,
      MONEYPULATOR_BOOTSTRAP_ADMIN_TOKEN: BOOTSTRAP_TOKEN,
      MONEYPULATOR_LOG_LEVEL: "warning",
    },
    REPO_ROOT,
  );
  await waitReady(`${BACKEND_URL}/health/live`);

  console.log("2/7  creating user + api key through the admin API…");
  const user = await api("POST", "/users", { username: "e2e_trader", role: "user" }, BOOTSTRAP_TOKEN);
  const key = await api(
    "POST",
    "/auth/api-keys",
    { user_id: user.id, label: "e2e smoke" },
    BOOTSTRAP_TOKEN,
  );
  if (!key.token.startsWith("mpk_")) throw new Error("api key was not minted");

  console.log("3/7  booting frontend dev server…");
  start(
    "vite",
    "npx",
    ["vite", "--host", "127.0.0.1", "--port", String(FRONTEND_PORT), "--strictPort"],
    { MONEYPULATOR_API_URL: BACKEND_URL },
    path.join(REPO_ROOT, "frontend"),
  );
  await waitReady(FRONTEND_URL);

  console.log("4/7  driving the real UI…");
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  page.setDefaultTimeout(15_000);
  const failures = [];
  const check = (label, fn) =>
    fn().then(
      () => console.log(`      ✓ ${label}`),
      (err) => {
        failures.push({ label, err: String(err).slice(0, 400) });
        console.error(`      ✗ ${label}\n        ${String(err).slice(0, 400)}`);
      },
    );

  // -- sign in with the real api key ---------------------------------- //
  await page.goto(FRONTEND_URL);
  await check("login screen renders", () =>
    page.getByLabel("API key").waitFor({ state: "visible" }));
  await shot(page, "01-login");
  await page.getByLabel("API key").fill(key.token);
  await page.getByRole("button", { name: "Sign in" }).click();
  await check("session established (whoami hydrated)", () =>
    page.getByRole("navigation", { name: "Main navigation" }).waitFor());
  await check("username shown in topbar", () =>
    page.getByText("e2e_trader").first().waitFor());
  await shot(page, "02-signed-in");

  // -- create a conversation ------------------------------------------ //
  await page.getByRole("button", { name: "+ New" }).click();
  await page.getByLabel("Title", { exact: true }).fill("E2E smoke conversation");
  await page.getByRole("button", { name: "Create" }).click();
  await check("conversation created and opened", () =>
    page.getByRole("heading", { name: "E2E smoke conversation" }).waitFor());

  // -- run a real research mission from the composer ------------------ //
  await page.getByRole("button", { name: "Research", exact: true }).click();
  await page
    .getByLabel("Message")
    .fill("Position sizing check\n25000 / 10\n2 * 21");
  await check("expressions auto-detected from the message", async () => {
    // Wait for React to flush the auto-detection into the textarea.
    await page.waitForFunction(
      () => {
        const el = document.querySelector("#expr-input");
        return el && el.value.includes("2 * 21");
      },
      null,
      { timeout: 10_000 },
    );
  });
  await page.getByRole("button", { name: "Run research" }).click();
  await check("mission result card renders the real server-computed answer", () =>
    page.getByText("research_question", { exact: true }).waitFor());
  await check("deterministic answer 2500 rendered", () =>
    page.getByText("2500", { exact: true }).waitFor());
  await check("answer 42 rendered", () => page.getByText("42", { exact: true }).waitFor());
  await shot(page, "03-mission-result");

  // -- reload: persisted history restores ------------------------------ //
  await page.reload();
  await check("history persists after reload (question)", () =>
    page.getByText("Position sizing check", { exact: false }).first().waitFor());
  await check("history persists after reload (answer)", () =>
    page.getByText("2500", { exact: true }).waitFor());
  await shot(page, "04-after-reload");

  // -- honest market state on the workspace --------------------------- //
  await page.getByRole("link", { name: "Workspace" }).click();
  await check("market data shown honestly as not connected", () =>
    page.getByText("Market data not connected").waitFor());
  await shot(page, "05-workspace");

  // -- sign out: server-side session revocation ----------------------- //
  await page.getByRole("button", { name: "Sign out" }).click();
  await check("back on the login screen after sign-out", () =>
    page.getByRole("button", { name: "Sign in" }).waitFor());
  await shot(page, "06-signed-out");

  await browser.close();

  console.log("5/7  stopping services…");
  for (const child of children) child.kill("SIGTERM");

  // Integration fix (Lin, Mission 03): wait (bounded) for the spawned
  // services to actually exit. Without this the node process could
  // outlive its inherited stdout pipes and hang nondeterministically -
  // fatal for CI reliability. SIGKILL anything still alive after 5s.
  await Promise.all(
    children.map(
      (child) =>
        new Promise((resolve) => {
          if (child.exitCode !== null) return resolve();
          const timer = setTimeout(() => {
            try {
              child.kill("SIGKILL");
            } catch {
              /* already gone */
            }
            resolve();
          }, 5_000);
          child.on("exit", () => {
            clearTimeout(timer);
            resolve();
          });
        })
    )
  );

  console.log("6/7  result:");
  if (failures.length > 0) {
    console.error(`      SMOKE FAILED — ${failures.length} step(s) failed`);
    process.exitCode = 1;
  } else {
    console.log("      SMOKE PASSED — all steps green");
  }

  console.log(`7/7  screenshots: ${SHOT_DIR}`);
  if (process.env.E2E_KEEP_DB !== "1") {
    rmSync(dbDir, { recursive: true, force: true });
  }
  // Deterministic exit: no lingering handles can keep the process alive.
  process.exit(process.exitCode ?? 0);
}

main()
  .catch((err) => {
    console.error("smoke run crashed:", err);
    process.exitCode = 1;
  })
  .finally(() => {
    for (const child of children) {
      try {
        child.kill("SIGTERM");
      } catch {
        /* already gone */
      }
    }
  });
