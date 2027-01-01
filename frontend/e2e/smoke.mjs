/**
 * MORGÆN E2E smoke — Mission 03 integrated workstation.
 *
 * Runs the REAL platform stack: FastAPI backend (real migrations, real
 * auth, real tools/workflows/worker contracts) + the frontend dev
 * server + a real browser. Market data flows through the REAL Binance
 * provider code path, pointed at a LOCAL DETERMINISTIC MIRROR
 * (MONEYPULATOR_MARKET_DATA_BASE_URL — the platform's documented override
 * for tests/mirrors) because CI must not depend on Binance reachability.
 * The mirror is labelled everywhere in output as a mirror; nothing claims
 * live Binance connectivity. (Live Binance variants exist in the backend
 * suite behind MONEYPULATOR_LIVE_TESTS=1.)
 *
 * Verified paths:
 *  1. api-key sign-in -> session; whoami in the topbar
 *  2. conversation: math research mission (deterministic) + persistence
 *  3. market: provider health bar, real candle chart, forming-candle
 *     marker, bid/ask/mid/spread from the quote tool
 *  4. alerts: rule create -> evaluate -> trigger -> platform notification
 *  5. research: catalog -> fetch candles -> strategy_research mission ->
 *     evidence card (real action, verbatim no-probability note) + levels
 *  6. paper: SIMULATED labels, account create, mission lifecycle
 *     (paused -> running -> tick -> paused -> completed) with the
 *     platform's honest gating displayed
 *  7. responsive: mobile viewport renders bottom navigation + chart
 *  8. reload persistence; sign-out revokes the session server-side
 */

import { spawn, spawnSync } from "node:child_process";
import { mkdirSync, rmSync } from "node:fs";
import { writeFile as writeFileAsync } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { createServer } from "node:http";
import { chromium } from "playwright";

const REPO_ROOT = path.resolve(import.meta.dirname, "..", "..");
/**
 * E2E PROFILES (Mission 07 §2):
 *
 *  - supplemental (default): peer-compatibility evidence against ONE named
 *    backend worktree. Probe-gated steps SKIP loudly with named blockers.
 *    This is NOT integrated proof and is labelled as such everywhere.
 *
 *  - unified: the single-candidate profile. Requires E2E_BACKEND_DIR (the
 *    authorised integration candidate worktree) and REFUSES to run unless
 *    ONE backend process + ONE database serves every required contract:
 *    auth, AI, files, research.chart, documents.research, dataset.csv,
 *    market data, SSE v2 and paper missions. The candidate's exact git
 *    identity (branch, full SHA, dirty state) is verified before boot and
 *    recorded in the machine-readable report. Optional E2E_CANDIDATE_SHA
 *    pins the expected full SHA — a mismatch refuses the run.
 *
 * The platform backend under test defaults to this branch's tree; point
 * E2E_BACKEND_DIR (and E2E_PYTHON) at a platform worktree to exercise
 * endpoints that are not integrated into this branch yet (Lin's AI stack).
 * The harness probes for them and SKIPS (loudly, never silently) what the
 * tree does not serve — except in the unified profile, where an absent
 * required contract is a REFUSAL, never a skip.
 */
const PROFILE = process.env.E2E_PROFILE === "unified" ? "unified" : "supplemental";
const BACKEND_DIR = process.env.E2E_BACKEND_DIR ?? REPO_ROOT;
const BACKEND_PYTHON = process.env.E2E_PYTHON ?? "python";
const CANDIDATE_SHA = process.env.E2E_CANDIDATE_SHA?.trim() || null;
const REPORT_PATH =
  process.env.E2E_REPORT?.trim() ||
  path.join(tmpdir(), `morgaen-e2e-report-${PROFILE}-${Date.now()}.json`);
const BACKEND_PORT = 8871;
const FRONTEND_PORT = 5199;
const BACKEND_URL = `http://127.0.0.1:${BACKEND_PORT}`;
const FRONTEND_URL = `http://127.0.0.1:${FRONTEND_PORT}`;
const SHOT_DIR = path.join(tmpdir(), "morgaen-e2e-shots");

const BOOTSTRAP_TOKEN =
  "e2e-bootstrap-" + Math.random().toString(36).slice(2) + "-not-a-real-secret";

/** Run a command and capture stdout (for identity probes, not services). */
function capture(command, args, cwd) {
  const res = spawnSync(command, args, { cwd, encoding: "utf8", timeout: 15_000 });
  if (res.status !== 0) return null;
  return res.stdout.trim();
}

/** Git identity of a worktree (component-SHA manifest, Lin dac2787 style). */
function gitIdentity(dir) {
  return {
    component: "moneypulator-backend",
    backend_dir: dir,
    branch: capture("git", ["rev-parse", "--abbrev-ref", "HEAD"], dir),
    commit: capture("git", ["rev-parse", "HEAD"], dir),
    dirty: (capture("git", ["status", "--porcelain"], dir) ?? "unknown") !== "",
  };
}

/** The machine-readable E2E report (Mission 07 §2), written on every exit. */
const report = {
  schema: "morgaen-e2e-report/1",
  profile: PROFILE,
  classification:
    PROFILE === "unified" ? "UNIFIED-CANDIDATE" : "SUPPLEMENTAL-PEER-COMPATIBILITY",
  generated_at: new Date().toISOString(),
  frontend: {
    component: "morgaen-frontend",
    ...gitIdentity(REPO_ROOT),
  },
  candidate: null,
  environment: {
    node: process.version,
    os: `${process.platform} ${process.arch}`,
    backend_python: BACKEND_PYTHON,
    demo_broker: process.env.E2E_DEMO_BROKER?.trim() || null,
    market_data: "local Binance-shaped mirror (deterministic fixture; live SSE)",
  },
  preflight: { required: [], verdict: null, refusal_reasons: [] },
  backend_identity: { migration_heads: null, registered_tools: [] },
  provider_capabilities: {},
  steps: [],
  summary: { passed: 0, failed: 0, skipped: 0, total: 0, exit_code: null },
};

async function writeReport(exitCode) {
  // Counts are derived from the recorded steps on EVERY path — a crashed
  // run must never report zeros for steps that already ran.
  report.summary.passed = report.steps.filter((st) => st.status === "passed").length;
  report.summary.failed = report.steps.filter((st) => st.status === "failed").length;
  report.summary.skipped = report.steps.filter((st) => st.status === "skipped").length;
  report.summary.total = report.steps.length;
  report.summary.exit_code = exitCode;
  try {
    await writeFileAsync(REPORT_PATH, JSON.stringify(report, null, 2) + "\n");
    console.log(`      machine-readable report: ${REPORT_PATH}`);
  } catch (err) {
    console.error(`      report write failed: ${String(err)}`);
  }
}

/** Child processes to tear down no matter how the run ends. */
const children = [];
/**
 * Kill an entire child PROCESS GROUP. Spawning detached puts each child in
 * its own group; killing -pid reaches the grandchildren too (npx -> node ->
 * vite). A plain child.kill() leaves the real server orphaned holding its
 * port — observed live: the next run's dev server then failed to bind and
 * the run silently proceeded against the orphan until it died on EPIPE.
 */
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
  const child = spawn(command, args, {
    cwd,
    env: { ...process.env, ...env },
    stdio: ["ignore", "pipe", "pipe"],
    detached: true, // own process group so teardown kills the whole tree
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

// ------------------------------------------------------------------ //
// Local Binance-shaped mirror (deterministic, time-anchored)
// ------------------------------------------------------------------ //

const INTERVAL_SECONDS = {
  "1m": 60, "5m": 300, "15m": 900, "30m": 1800,
  "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800,
};

/** Deterministic uptrend so strategies see coherent structure. */
function priceAt(i) {
  return 60000 + i * 40;
}

/** Test-controlled provider fault injection (honest 503/429 envelopes). */
const mirrorFault = { mode: "none", hits: 0 };

/** Deterministic uptrend so strategies see coherent structure. */

function startMirror() {
  const server = createServer((req, res) => {
    const url = new URL(req.url, "http://mirror.local");
    const send = (status, body) => {
      const payload = JSON.stringify(body);
      res.writeHead(status, { "Content-Type": "application/json" });
      res.end(payload);
    };
    // Harness control: flip provider behaviour for outage/rate-limit tests.
    if (url.pathname === "/__test/fault") {
      const mode = url.searchParams.get("mode") ?? "none";
      mirrorFault.mode = mode;
      mirrorFault.hits = 0;
      return send(200, { mode });
    }
    if (mirrorFault.mode !== "none" && url.pathname.startsWith("/api/v3/")) {
      mirrorFault.hits += 1;
      if (mirrorFault.mode === "outage") {
        return send(503, { code: -1003, msg: "Service Unavailable (injected by the test mirror)" });
      }
      if (mirrorFault.mode === "ratelimit" && mirrorFault.hits > 1) {
        return send(429, { code: -1003, msg: "Too many requests (injected by the test mirror)" });
      }
      // "stale": serve a window anchored SIX HOURS in the past — the last
      // closed candle never advances. A paper tick on this data must be an
      // honest duplicate (same closed candle), never a new execution from
      // stale data.
      if (mirrorFault.mode === "stale" && url.pathname === "/api/v3/klines") {
        const interval = url.searchParams.get("interval") ?? "1h";
        const limit = Math.min(Number(url.searchParams.get("limit") ?? 100), 1000);
        const step = (INTERVAL_SECONDS[interval] ?? 3600) * 1000;
        const lastOpen = Date.now() - 6 * 3600_000;
        const rows = [];
        for (let i = 0; i < limit; i++) {
          const openMs = lastOpen - (limit - 1 - i) * step;
          const close = priceAt(i);
          rows.push([
            openMs, String(close - 20), String(close + 30), String(close - 50),
            String(close), "100", openMs + step - 1, "1", "1", "1", "1", "0",
          ]);
        }
        return send(200, rows);
      }
    }
    if (url.pathname === "/api/v3/time") {
      return send(200, { serverTime: Date.now() });
    }
    if (url.pathname === "/api/v3/ticker/bookTicker") {
      const last = priceAt(119);
      return send(200, {
        symbol: url.searchParams.get("symbol") ?? "BTCUSDT",
        bidPrice: String(last - 5),
        askPrice: String(last + 5),
      });
    }
    if (url.pathname === "/api/v3/klines") {
      const interval = url.searchParams.get("interval") ?? "1h";
      const limit = Math.min(Number(url.searchParams.get("limit") ?? 100), 1000);
      const step = (INTERVAL_SECONDS[interval] ?? 3600) * 1000;
      // Last candle opened half an interval ago -> still forming
      // (completeness is computed from open time by the provider).
      const lastOpen = Date.now() - step / 2;
      const rows = [];
      for (let i = 0; i < limit; i++) {
        const openMs = lastOpen - (limit - 1 - i) * step;
        const close = priceAt(i);
        const open = close - 20;
        rows.push([
          openMs,
          String(open),
          String(close + 30),
          String(open - 30),
          String(close),
          String(100 + i),
          openMs + step - 1,
          "1",
          "1",
          "1",
          "1",
          "0",
        ]);
      }
      return send(200, rows);
    }
    return send(404, { error: `mirror: no route for ${url.pathname}` });
  });
  // Port 0 = OS-assigned free port: no collisions between runs.
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => resolve(server));
  });
}

// ------------------------------------------------------------------ //

async function main() {
  mkdirSync(SHOT_DIR, { recursive: true });
  const dbDir = path.join(tmpdir(), `morgaen-e2e-${Date.now()}`);
  mkdirSync(dbDir, { recursive: true });
  const dbUrl = `sqlite:///${path.join(dbDir, "e2e.db")}`;

  console.log(
    PROFILE === "unified"
      ? "0/8  PROFILE: unified candidate — ONE backend, ONE database; refusal if any required contract is absent."
      : "0/8  PROFILE: supplemental (peer-compatibility evidence — NOT integrated proof).",
  );

  // -- candidate identity (unified: verified BEFORE anything boots) ----- //
  const candidate = gitIdentity(BACKEND_DIR);
  report.candidate = candidate;
  if (PROFILE === "unified") {
    const refusals = [];
    if (!process.env.E2E_BACKEND_DIR) {
      refusals.push(
        "E2E_BACKEND_DIR is required for the unified profile — point it at the authorised integration candidate worktree.",
      );
    }
    if (candidate.branch == null || candidate.commit == null) {
      refusals.push(
        `backend dir is not a git worktree (branch/commit unreadable): ${BACKEND_DIR}`,
      );
    }
    if (candidate.dirty) {
      refusals.push(
        "candidate worktree is DIRTY — a unified green result must be reproducible from the committed tree; commit or stash first.",
      );
    }
    if (CANDIDATE_SHA && candidate.commit !== CANDIDATE_SHA) {
      refusals.push(
        `candidate SHA mismatch: E2E_CANDIDATE_SHA=${CANDIDATE_SHA} but the worktree HEAD is ${candidate.commit}.`,
      );
    }
    if (refusals.length > 0) {
      console.error("UNIFIED PROFILE REFUSED — candidate identity check failed:");
      for (const r of refusals) console.error(`      - ${r}`);
      report.preflight.verdict = "refused";
      report.preflight.refusal_reasons.push(...refusals);
      await writeReport(2);
      process.exit(2);
    }
    console.log(`     candidate: ${candidate.branch} @ ${candidate.commit} (clean tree)`);
  }

  console.log("1/8  starting local Binance-shaped mirror (deterministic)…");
  const mirror = await startMirror();
  const mirrorPort = mirror.address().port;

  console.log("2/8  booting platform backend (provider=binance -> mirror)…");
  // Optional: enable the platform's documented demo-broker venue (Eurelia's
  // internal PAPER simulator is selected via MONEYPULATOR_DEMO_BROKER=
  // paper-simulated). Unset (the default, and always for the Lin candidate
  // runs) nothing is sent — the platform reports its own unconfigured truth.
  const demoBroker = process.env.E2E_DEMO_BROKER?.trim();
  if (demoBroker) {
    console.log(`     demo broker override: ${demoBroker} (the platform's documented venue setting)`);
  }
  const brokerEnv = demoBroker ? { MONEYPULATOR_DEMO_BROKER: demoBroker } : {};
  start(
    "backend",
    BACKEND_PYTHON,
    ["-m", "uvicorn", "moneypulator.app:create_app", "--factory", "--port", String(BACKEND_PORT)],
    {
      MONEYPULATOR_DATABASE_URL: dbUrl,
      MONEYPULATOR_BOOTSTRAP_ADMIN_TOKEN: BOOTSTRAP_TOKEN,
      MONEYPULATOR_LOG_LEVEL: "warning",
      MONEYPULATOR_MARKET_DATA_PROVIDER: "binance",
      MONEYPULATOR_MARKET_DATA_BASE_URL: `http://127.0.0.1:${mirrorPort}`,
      ...brokerEnv,
    },
    BACKEND_DIR,
  );
  await waitReady(`${BACKEND_URL}/health/live`);

  console.log("2b/8 starting the mission worker (durable queue executor)…");
  start(
    "worker",
    BACKEND_PYTHON,
    ["-m", "moneypulator.worker"],
    {
      MONEYPULATOR_DATABASE_URL: dbUrl,
      MONEYPULATOR_LOG_LEVEL: "warning",
      MONEYPULATOR_WORKER_POLL_INTERVAL_SECONDS: "0.5",
      // The worker executes the SAME workloads as the API — including
      // market-data mission ticks (demo.mission.start schedules them).
      // Without the provider config its ticks pause missions with the
      // platform's honest "market data is unconfigured" error.
      MONEYPULATOR_MARKET_DATA_PROVIDER: "binance",
      MONEYPULATOR_MARKET_DATA_BASE_URL: `http://127.0.0.1:${mirrorPort}`,
      ...brokerEnv,
    },
    BACKEND_DIR,
  );

  console.log("3/8  creating user + api key through the admin API…");
  const user = await api("POST", "/users", { username: "e2e_trader", role: "user" }, BOOTSTRAP_TOKEN);
  const key = await api(
    "POST",
    "/auth/api-keys",
    { user_id: user.id, label: "e2e smoke" },
    BOOTSTRAP_TOKEN,
  );
  if (!key.token.startsWith("mpk_")) throw new Error("api key was not minted");

  // Probe the platform's AI surface (Lin's stack). This branch has not
  // integrated it yet, so against this tree the live AI step is SKIPPED
  // with a named blocker — never silently, never faked.
  const authed = (p2) =>
    fetch(`${BACKEND_URL}/api/v1${p2}`, {
      headers: { Authorization: `Bearer ${key.token}` },
    })
      .then((r) => r.status)
      .catch(() => 0);
  const aiProbe = await authed("/ai/models");
  const aiLive = aiProbe === 200;
  const filesProbe = await authed("/files");
  const filesLive = filesProbe === 200;
  // The SSE endpoint: unauthenticated GET -> 401 when present, 404 when the
  // build lacks Eurelia's streaming module.
  const sseProbe = await fetch(`${BACKEND_URL}/api/v1/market/stream?instrument=BTCUSDT`)
    .then((r) => r.status)
    .catch(() => 0);
  const sseLive = sseProbe === 401 || sseProbe === 200;
  // Canonical research workflows (Zhimski): research.chart /
  // documents.research resolve Lin's file tools BY NAME — they are only
  // OPERATIONAL on a build that registers both layers.
  const toolList = await authed("/tools")
    .then((status) => (status === 200 ? fetch(`${BACKEND_URL}/api/v1/tools`, {
      headers: { Authorization: `Bearer ${key.token}` },
    }).then((r) => r.json()) : null))
    .catch(() => null);
  const toolStatus = (name) =>
    (toolList?.items ?? toolList ?? []).find((t) => t.name === name)?.status ?? "absent";
  const paperVenueLive = toolStatus("demo.order.submit") === "operational";
  const chartResearchLive = toolStatus("research.chart") === "operational";
  const documentsResearchLive = toolStatus("documents.research") === "operational";
  const datasetLive = toolStatus("dataset.csv") === "operational";
  const marketCandlesLive = toolStatus("market.candles") === "operational";
  const paperMissionLive = toolStatus("demo.mission.create") === "operational";
  const strategyResearchLive = toolStatus("research.strategies") === "operational";

  // Machine-readable backend identity: every registered tool with its live
  // status, plus the run database's migration head(s).
  report.backend_identity.registered_tools = (toolList?.items ?? toolList ?? []).map(
    (t) => ({ name: t.name, status: t.status ?? "unknown" }),
  );
  const dbFile = dbUrl.replace("sqlite:///", "");
  const migrationHeads = capture(
    BACKEND_PYTHON,
    [
      "-c",
      "import sqlite3,sys;print(';'.join(r[0] for r in sqlite3.connect(sys.argv[1]).execute('SELECT version_num FROM alembic_version')))",
      dbFile,
    ],
    BACKEND_DIR,
  );
  report.backend_identity.migration_heads = migrationHeads ? migrationHeads.split(";") : null;

  // Provider capability states for the report (the platform's own probes).
  let rosterSummary = null;
  // Mission 10 §3/§4: the live-turn steps run only when the platform's own
  // roster reports a routable free model RIGHT NOW. When it does not
  // (quota exhaustion, unconfigured provider, open circuits), those steps
  // are recorded skips carrying the platform's exact per-model states — a
  // skipped live turn is never turned into a pass, and no fixture answers
  // in its place. The composer's honest blocked path is asserted instead
  // (cancellation-recovery step below).
  let aiEligible = false;
  let aiBlockedDetail = null;
  if (aiLive) {
    try {
      const roster = await fetch(`${BACKEND_URL}/api/v1/ai/models`, {
        headers: { Authorization: `Bearer ${key.token}` },
      }).then((r) => r.json());
      const models = Array.isArray(roster) ? roster : [];
      const state = (m) =>
        m.governance_state ??
        (m.provider_status === "operational" ? "reachable" : m.provider_status);
      rosterSummary = {
        configured: models.length,
        free_configured: models.filter((m) => m.free_tier).length,
        free_reachable: models.filter((m) => m.free_tier && state(m) === "reachable").length,
      };
      aiEligible = rosterSummary.free_reachable > 0;
      aiBlockedDetail =
        models
          .filter((m) => m.free_tier)
          .map(
            (m) =>
              `${m.model_id}=${state(m)}${m.circuit_state ? ` (circuit ${m.circuit_state})` : ""}`,
          )
          .join(", ") || "no free model configured";
    } catch {
      rosterSummary = { configured: null, free_configured: null, free_reachable: null };
      aiBlockedDetail = "roster fetch failed — availability unknown";
    }
  }
  report.provider_capabilities = {
    ai_routes: aiLive,
    ai_roster: rosterSummary,
    files_routes: filesLive,
    research_chart: toolStatus("research.chart"),
    documents_research: toolStatus("documents.research"),
    dataset_csv: toolStatus("dataset.csv"),
    market_candles: toolStatus("market.candles"),
    sse_stream: sseLive,
    paper_mission_create: toolStatus("demo.mission.create"),
    paper_venue: toolStatus("demo.order.submit"),
  };

  // ---- unified preflight: refusal, never a silent split --------------- //
  if (PROFILE === "unified") {
    // ---- contract-shape checks (Mission 08: observed_facts, strategy_name) //
    // observed_facts: the API boundary CANNOT prove this contract — Lin's
    // SpecialistOut serializes evidence as dict[str, Any] (the typed
    // SpecialistEvidence model lives in his runtime layer), so the OpenAPI
    // carries no property names. Recorded honestly; the canonical keys are
    // enforced FUNCTIONALLY by this run's live AI-turn step, which fails
    // unless a real specialist's observed:/deterministic: evidence renders
    // from the actual wire data (and by the historical-reload step on the
    // persisted metadata). Open request R8: a typed nested model at the
    // boundary would make this machine-verifiable pre-journey.
    report.evidence_contract = {
      consumer: "frontend/src/api/ai.ts SpecialistTurn.evidence",
      expected_keys: ["observed_facts", "deterministic_calculations"],
      verification: "functional: the live agent-turn journey step asserts a VISIBLE observed:/deterministic: line from real wire data; the schema boundary is dict[str, Any] (untyped) and cannot prove it",
      note:
        "Zhimski's strategy/chart evidence uses calculations (verified separately at e9d5d86); the two contracts are deliberately NOT aliased.",
    };
    // strategy_name: demo.mission.create's input schema must REQUIRE it
    // (both Lin's and Eurelia's input models: min_length=1).
    const missionCreateTool = (toolList?.items ?? toolList ?? []).find(
      (t) => t.name === "demo.mission.create",
    );
    const strategyNameRequired = Boolean(
      missionCreateTool?.input_schema?.required?.includes("strategy_name"),
    );
    report.evidence_contract.strategy_name_required = {
      ok: strategyNameRequired,
      detail: missionCreateTool?.input_schema
        ? `required: ${JSON.stringify(missionCreateTool.input_schema.required ?? [])}`
        : "input_schema not exposed by this build",
    };

    const required = [
      { name: "auth (admin user + api key minted)", ok: key.token.startsWith("mpk_") },
      { name: "AI routes (GET /ai/models)", ok: aiLive },
      { name: "files routes (GET /files)", ok: filesLive },
      { name: "tool research.chart operational", ok: chartResearchLive },
      { name: "tool documents.research operational", ok: documentsResearchLive },
      { name: "tool dataset.csv operational", ok: datasetLive },
      { name: "tool research.strategies operational (strategy research journey)", ok: strategyResearchLive },
      { name: "tool market.candles operational", ok: marketCandlesLive },
      { name: "SSE stream endpoint served", ok: sseLive },
      { name: "tool demo.mission.create operational", ok: paperMissionLive },
      { name: "contract: demo.mission.create input schema requires strategy_name (live tool registry)", ok: strategyNameRequired },
      // NOTE: the observed_facts evidence contract is NOT preflight-checkable
      // (the API boundary is an untyped dict — recorded above); the unified
      // run enforces it FUNCTIONALLY at the live agent-turn step.
    ];
    report.preflight.required = required.map((r) => ({
      contract: r.name,
      satisfied: r.ok,
    }));

    // ---- single-backend proof (Mission 08: never silently split) ------- //
    // (a) Exactly ONE backend process serves every probe above: all
    //     probes hit BACKEND_URL and there is exactly one uvicorn child.
    const uvicornChildren = children.filter((c) =>
      c.spawnargs?.some((a) => String(a).includes("uvicorn")),
    );
    // (b) The run DATABASE belongs to THIS candidate: its migration head
    //     must equal the candidate worktree's alembic graph head.
    const treeHeads = capture(BACKEND_PYTHON, [
      "-c",
      "import sys;sys.path.insert(0,'.');"
        + "from alembic.config import Config;"
        + "from alembic.script import ScriptDirectory;"
        + "cfg=Config('alembic.ini');"
        + "print(';'.join(ScriptDirectory.from_config(cfg).get_heads()))",
    ], BACKEND_DIR);
    const dbHeads = report.backend_identity.migration_heads ?? [];
    const singleBackendOk =
      uvicornChildren.length === 1 &&
      Boolean(treeHeads) &&
      treeHeads.split(";").sort().join(";") === [...dbHeads].sort().join(";");
    report.preflight.single_backend = {
      ok: singleBackendOk,
      backend_processes: uvicornChildren.length,
      candidate_alembic_heads: treeHeads ? treeHeads.split(";") : null,
      run_database_heads: dbHeads,
      note:
        "ONE backend process + ONE database: every probe hits this process; the run DB's migration head equals the candidate worktree's alembic head (a foreign DB would refuse).",
    };
    if (!singleBackendOk) {
      report.preflight.refusal_reasons.push(
        `single-backend proof failed: ${uvicornChildren.length} backend process(es); candidate heads ${treeHeads} vs DB heads ${dbHeads.join(";")}`,
      );
    }
    required.push({
      name: "single backend + single database (process count + migration-head ownership)",
      ok: singleBackendOk,
    });
    report.preflight.required = required.map((r) => ({
      contract: r.name,
      satisfied: r.ok,
    }));
    const missing = required.filter((r) => !r.ok);
    if (missing.length > 0) {
      console.error(
        "UNIFIED PROFILE REFUSED — the candidate does not serve every required contract on ONE backend:",
      );
      for (const m of missing) console.error(`      - ${m.name}`);
      console.error(
        "      The unified journey must run against ONE backend and ONE database; it is never split across builds.",
      );
      report.preflight.verdict = "refused";
      report.preflight.refusal_reasons.push(
        ...missing.map((m) => `required contract absent: ${m.name}`),
      );
      await writeReport(2);
      await new Promise((resolve) => mirror.close(resolve));
      for (const child of children) child.kill("SIGTERM");
      process.exit(2);
    }
    report.preflight.verdict = "pass";
    console.log("     preflight PASSED — every required contract served by this one backend.");
  }

  // Recorded skips (supplemental profile): each probe-gated journey step
  // that will not run is reported with its exact reason.
  const recordSkip = (step, reason) => {
    report.steps.push({ name: step, status: "skipped", classification: "not-run", detail: reason });
  };
  console.log(
    aiLive
      ? "     AI routes present — live model-backed agent turn will run (z-ai CLI provider)."
      : `     AI routes NOT served by this backend tree (probe -> ${aiProbe}). Live AI step SKIPPED. Named blocker: Lin's AI stack (branch agent/lin-platform) is not integrated into this branch yet.`,
  );
  if (!aiLive) {
    recordSkip(
      "AI: real multi-agent turn answered with recorded provenance",
      `AI routes not served by this backend (probe -> ${aiProbe}); named blocker: Lin's AI stack is not integrated into this branch.`,
    );
  }
  console.log(
    filesLive
      ? "     Files routes present — chart-screenshot workflow will run live (upload + file.image.analyze)."
      : `     Files routes NOT served by this backend tree (probe -> ${filesProbe}). Chart workflow step SKIPPED. Named blocker: Lin's files module (branch agent/lin-platform) is not integrated into this branch yet.`,
  );
  if (!filesLive) {
    recordSkip(
      "chart: uploaded through the signed file intake (file id + sha256)",
      `Files routes not served (probe -> ${filesProbe}); named blocker: Lin's files module is not integrated into this branch.`,
    );
  }
  console.log(
    sseLive
      ? "     SSE stream endpoint present — live market stream steps will run."
      : `     SSE stream endpoint NOT served by this backend tree (probe -> ${sseProbe}). Live stream steps SKIPPED. Named blocker: Eurelia's streaming module (branch agent/eurelia-market) is not integrated into this branch yet.`,
  );
  if (!sseLive) {
    recordSkip(
      "SSE: subscribed + live phase with truthful transport label",
      `SSE endpoint not served (probe -> ${sseProbe}); named blocker: Eurelia's streaming module is not integrated into this branch.`,
    );
    recordSkip(
      "SSE v2: provider + quality fields from the live events",
      "SSE endpoint not served (as above).",
    );
  }
  console.log(
    datasetLive
      ? "     dataset.csv tool registered — dataset validation step will run live."
      : `     dataset.csv tool NOT registered on this build. Dataset validation step SKIPPED (unit-tested against Zhimski's verified contract). Named blocker: Zhimski's dataset module is not integrated into this branch yet.`,
  );
  if (!datasetLive) {
    recordSkip(
      "documents: CSV validated as an OHLCV dataset (Zhimski tool)",
      `dataset.csv is ${toolStatus("dataset.csv")} on this build; unit-tested against Zhimski's verified contract.`,
    );
  }
  console.log(
    chartResearchLive
      ? "     research.chart OPERATIONAL — canonical chart research will run live."
      : `     research.chart ${toolStatus("research.chart")} on this build. Canonical chart research step SKIPPED (unit-tested against Zhimski's 25eca0b contract; the layered fallback runs). Named blocker: no single build registers Lin's file layer + Zhimski's research tools.`,
  );
  if (!chartResearchLive) {
    recordSkip(
      "chart research: CANONICAL research.chart workflow runs live",
      `research.chart is ${toolStatus("research.chart")} on this build; unit-tested against Zhimski's verified contract; the layered fallback runs.`,
    );
  }
  console.log(
    documentsResearchLive
      ? "     documents.research OPERATIONAL — canonical document research will run live."
      : `     documents.research ${toolStatus("documents.research")} on this build. Canonical document research step SKIPPED (unit-tested; the extraction fallback runs). Named blocker: as above.`,
  );
  if (!documentsResearchLive) {
    recordSkip(
      "documents research: CANONICAL documents.research pipeline runs live",
      `documents.research is ${toolStatus("documents.research")} on this build; unit-tested against Zhimski's verified contract; the extraction fallback runs.`,
    );
  }
  console.log(
    `     paper venue (demo.order.submit): ${toolStatus("demo.order.submit")} — recorded as a capability state (the venue is the lead's integration decision; mission lifecycle steps assert the platform's own truth either way).`,
  );

  console.log("4/8  booting frontend dev server…");
  start(
    "vite",
    "npx",
    ["vite", "--host", "127.0.0.1", "--port", String(FRONTEND_PORT), "--strictPort"],
    { MONEYPULATOR_API_URL: BACKEND_URL },
    path.join(REPO_ROOT, "frontend"),
  );
  await waitReady(FRONTEND_URL);

  console.log("5/8  driving the real UI…");
  const browser = await chromium.launch();
  globalThis.__e2eBrowser = browser;
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  page.setDefaultTimeout(20_000);
  const failures = [];
  // Every journey step lands in the machine-readable report with an
  // explicit evidence classification: live | simulated | fixture:<what>.
  const check = (label, fn, classification = "live") =>
    fn().then(
      () => {
        report.steps.push({ name: label, status: "passed", classification });
        console.log(`      ✓ ${label}`);
      },
      (err) => {
        failures.push({ label, err: String(err).slice(0, 400) });
        report.steps.push({
          name: label,
          status: "failed",
          classification,
          detail: String(err).slice(0, 400),
        });
        console.error(`      ✗ ${label}\n        ${String(err).slice(0, 400)}`);
      },
    );

  // -- sign in --------------------------------------------------------- //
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

  // -- conversation: math research (Mission 02 path, still real) ------- //
  await page.getByRole("button", { name: "+ New" }).click();
  await page.getByLabel("Title", { exact: true }).fill("E2E smoke conversation");
  await page.getByRole("button", { name: "Create" }).click();
  await check("conversation created and opened", () =>
    page.getByRole("heading", { name: "E2E smoke conversation" }).waitFor());
  await page.getByRole("button", { name: "Math", exact: true }).click();
  await page.getByLabel("Message").fill("Sanity check\n25000 / 10\n2 * 21");
  await page.getByRole("button", { name: "Run research" }).click();
  await check("math mission: real server answer 2500", () =>
    page.getByText("2500", { exact: true }).waitFor());
  await shot(page, "03-math-mission");

  // -- background job on the REAL worker queue ------------------------- //
  await check("background job: worker executes it and the result lands in the thread", async () => {
    await page.getByRole("button", { name: "Math" }).click();
    await page.getByLabel("Background").check();
    await page.getByLabel("Message").fill("Background sanity\n31500 / 14");
    await page.getByRole("button", { name: "Run research" }).click();
    // The live job card appears (queued); the worker picks it up; the
    // completed mission persists into the thread with its real answer 2250.
    await page.getByText(/mission worker process/i).first().waitFor({ timeout: 15_000 });
    await page.getByText("2250", { exact: true }).waitFor({ timeout: 30_000 });
    // The tracker card is gone once the result is persisted.
    await page
      .getByText(/mission worker process/i)
      .first()
      .waitFor({ state: "detached", timeout: 10_000 });
  });
  await shot(page, "03b-background-job");

  // -- conversational AI: real multi-agent turn (when the tree serves it) //
  if (aiLive) {
    await check("AI roster visible in the sidebar (free models only)", async () => {
      await page.getByText("AI models").waitFor();
      await page.locator('[aria-label="AI model roster"] .agent-row').first().waitFor();
      // Mission 07 §4 regression (no paid fallback): the roster header is
      // explicitly free-tier-only and every paid row carries the exclusion
      // chip — the UI never offers a paid model. (The composer's gate —
      // enabled ONLY on a reachable FREE model — is unit-tested; the real
      // turn below runs on the free model.)
      await page.getByText("free tier only").waitFor();
      const paidRows = await page
        .locator('[aria-label="AI model roster"] .agent-row', {
          hasText: "paid — excluded",
        })
        .count();
      const freeRows = await page
        .locator('[aria-label="AI model roster"] .agent-row')
        .count();
      if (freeRows === paidRows) {
        throw new Error(
          "roster shows only excluded rows — no free model would be eligible for the turn",
        );
      }
    });
    if (!aiEligible) {
      recordSkip(
        "AI: real multi-agent turn answered with recorded provenance",
        `platform roster reports no routable free model right now (${aiBlockedDetail}); the live turn is not fabricated and no fixture answers in its place — the composer's honest blocked path is asserted in the cancellation-recovery step`,
      );
    } else {
    await page.getByRole("button", { name: "✦ Ask AI" }).click();
    await page.getByLabel("Message").fill("Use the math tool to compute 6 * 7 and answer with the result.");
    // exact: the mode toggle is "✦ Ask AI" and name matching is substring-based.
    // Arm the wire capture BEFORE the click that fires the request: the
    // observed_facts contract is asserted on the REAL agent-turn response
    // (canonical keys on every specialist that returned evidence) —
    // deterministic regardless of how verbose the live model is.
    // The armed capture is marked handled up-front: a live-provider stall
    // must fail the STEP (below), never crash the harness with an
    // unhandled rejection racing the step's own failure.
    const turnResponsePromise = page
      .waitForResponse(
        (r) => r.url().includes("/agent-turn") && r.status() === 201,
        { timeout: 240_000 },
      )
      .catch(() => null);
    await page.getByRole("button", { name: "Ask AI", exact: true }).click();
    await check("AI: real multi-agent turn answered with recorded provenance", async () => {
      // Real planner + specialists on the free z-ai models: this can take
      // a while (real tool calls, real model latency, provider-side
      // negotiation retries under throttling — observed live at >120 s).
      await page.getByText(/Show agent activity/i).waitFor({ timeout: 240_000 });
      const answer = page.locator(".agent-turn-answer");
      await answer.waitFor({ timeout: 5_000 });
      const text = (await answer.textContent()) ?? "";
      if (text.trim().length === 0) throw new Error("assistant answer was empty");
      // Mission 08 regression, wire level: the canonical evidence keys.
      const turnResponse = await turnResponsePromise;
      if (turnResponse === null) {
        throw new Error(
          "the agent-turn response never arrived (201) within the budget — live provider stall",
        );
      }
      const turnJson = await turnResponse.json();
      const withEvidence = (turnJson.specialists ?? []).filter(
        (sp) => sp.evidence != null,
      );
      if (withEvidence.length === 0) {
        throw new Error("no specialist returned an evidence object on the wire");
      }
      for (const sp of withEvidence) {
        if (!Array.isArray(sp.evidence?.observed_facts)) {
          throw new Error(
            "specialist evidence on the wire lacks the canonical observed_facts array",
          );
        }
        if (!Array.isArray(sp.evidence?.deterministic_calculations)) {
          throw new Error(
            "specialist evidence on the wire lacks the canonical deterministic_calculations array",
          );
        }
      }
      // Mission 08 regression, UI level: the typed-evidence block renders;
      // when the wire carried content, the observed:/deterministic: lines
      // render too (a live turn may honestly return unstructured/empty
      // evidence lists — empty is rendered as empty, never fabricated).
      await page.getByRole("button", { name: /Show agent activity/i }).click();
      const evidenceSummary = page.getByText(/Typed evidence/i).first();
      await evidenceSummary.waitFor({ timeout: 10_000 });
      await evidenceSummary.click();
      const wireHasContent = withEvidence.some(
        (sp) =>
          (sp.evidence?.observed_facts ?? []).length > 0 ||
          (sp.evidence?.deterministic_calculations ?? []).length > 0,
      );
      if (wireHasContent) {
        await page
          .locator(".prov-specialist li", { hasText: /^(observed|deterministic):/i })
          .first()
          .waitFor({ timeout: 10_000 });
      }
    });
    await shot(page, "03c-ai-turn");
    }

    // -- Mission 10 §4: cancellation + queue release (the M09 cascade
    //    regression). Deterministic across BOTH honest provider states:
    //    - routable model: if a turn is still pending (throttled
    //      provider), stop waiting; else send one and cancel it
    //      immediately. The composer must release and the shared write
    //      queue must accept the next write.
    //    - no routable model (quota exhaustion / unconfigured — the §3
    //      negative case): the composer's gate disables the AI mode with
    //      the honest blocked notice, no paid fallback is offered, and
    //      non-AI writes still work — the recoverable composer.
    await check(
      "AI cancellation recovery: composer releases, write queue unblocked (M09 cascade regression)",
      async () => {
        if (!aiEligible) {
          // §3 negative: honest provider exhaustion, no fabricated reply.
          await page
            .getByText(/AI replies are blocked right now/i)
            .first()
            .waitFor({ timeout: 15_000 });
          await page
            .getByText(/never falls back to\s+a paid model/i)
            .first()
            .waitFor({ timeout: 5_000 });
          const askToggle = page.getByRole("button", { name: "✦ Ask AI" });
          if (await askToggle.isEnabled()) {
            throw new Error(
              "the Ask AI control is enabled although the roster reports no routable free model",
            );
          }
        } else {
          const stopBtn = page.getByRole("button", { name: "Stop waiting" });
          if (await stopBtn.isVisible().catch(() => false)) {
            await stopBtn.click();
          } else {
            await page.getByRole("button", { name: "✦ Ask AI" }).click();
            await page.getByLabel("Message").fill("Cancel this turn immediately.");
            // exact: the mode toggle is "✦ Ask AI" and name matching is
            // substring-based — without exact:true the locator resolves to
            // BOTH buttons and strict mode fails.
            await page.getByRole("button", { name: "Ask AI", exact: true }).click();
            await page.getByRole("button", { name: "Stop waiting" }).click();
          }
          // Composer released: the AI toggle is interactive again, and the
          // busy banner is gone (tolerant wait — the banner may already
          // have detached when the cancel landed).
          await page.getByRole("button", { name: "✦ Ask AI" }).waitFor({ timeout: 15_000 });
          await page
            .getByText(/Planner and specialists are working/i)
            .waitFor({ state: "detached", timeout: 10_000 })
            .catch(() => {});
        }
        // Shared queue-release probe (both branches): the write queue
        // accepts the next write — a note (POST) completes. Under the M09
        // cascade this POST starved behind the stalled turn; under the
        // blocked-provider state it must still work (recoverable composer).
        await page.getByRole("button", { name: "Note", exact: true }).click();
        await page.getByLabel("Message").fill("recovery note after cancellation");
        await page.getByRole("button", { name: "Save note" }).click();
        await page
          .getByText("recovery note after cancellation")
          .first()
          .waitFor({ timeout: 15_000 });
      },
    );
    await shot(page, "03d-ai-cancellation-recovery");
  }

  // -- market: provider bar, chart, quote ------------------------------ //
  await page.getByRole("link", { name: "Market" }).click();
  await check("provider bar shows binance + REST polling honestly", async () => {
    await page.getByText("binance", { exact: true }).first().waitFor();
    await page.getByText("REST polling · not a stream").waitFor();
  },
      "fixture: Binance-shaped mirror (deterministic)");
  await check("candle chart renders from real market.candles", async () => {
    await page.getByRole("img", { name: /candlestick chart/i }).waitFor();
    await page.getByText(/candles · provider binance/).waitFor();
  },
      "fixture: Binance-shaped mirror (deterministic)");
  await check("forming candle marked on the chart", () =>
    page.getByText(/last candle forming/i).waitFor(),
      "fixture: Binance-shaped mirror (deterministic)");
  await check("quote cells labelled bid/ask/mid/spread", async () => {
    for (const label of ["bid", "ask", "mid", "spread"]) {
      await page.getByText(label, { exact: true }).waitFor();
    }
  },
      "fixture: Binance-shaped mirror (deterministic)");
  await shot(page, "04-market");

  // -- live SSE stream (when the build serves the endpoint) ------------- //
  if (sseLive) {
    await page.getByRole("button", { name: "Start live stream" }).click();
    await check("SSE: subscribed + live phase with truthful transport label", async () => {
      await page.getByText("live", { exact: true }).waitFor({ timeout: 20_000 });
      await page
        .getByText(/Binance WebSocket upstream → platform SSE/i)
        .waitFor();
    });
    await check("SSE: developing candle rendered distinctly (complete flag)", async () => {
      // A genuine 1m kline tick arrives within seconds on a live feed —
      // this is the reliable live-data signal (verified live: Binance
      // klines with complete:false fan out through the stream).
      await page.getByText(/developing \(live\)|completed/i).waitFor({ timeout: 45_000 });
    });
    await check("SSE v2: provider + quality fields from the live events", async () => {
      // Schema v2 (fb42950): events carry provider + quality. The panel
      // renders exactly what the events say — never a hardcoded label.
      await page.getByText("provider: binance").waitFor({ timeout: 20_000 });
      await page.getByText(/quality: (live|historical)/i).waitFor({ timeout: 20_000 });
      await page.getByText(/SSE schema v2/i).waitFor();
    });
    // Quote (bookTicker) events were NOT observed live when subscribing
    // with a timeframe (the manager subscribes a kline stream); the quote
    // cells are covered by unit tests against the exact wire contract.
    // If they DO arrive, they must render — assert only absence of errors.
    await page.waitForTimeout(500);
    await shot(page, "04b-live-stream");
    await page.getByRole("button", { name: "Stop stream" }).click();
    await check("SSE: explicit stop ends the subscription", () =>
      page.getByRole("button", { name: "Start live stream" }).waitFor());

    // Quote-only subscription (Mission 09 §3): the platform's
    // subscribe(instrument, None) — bookTicker events, no klines by design.
    await check("SSE quote-only: bookTicker stream without a timeframe", async () => {
      await page
        .getByRole("combobox", { name: /Stream type/i })
        .selectOption("quotes");
      await page.getByRole("button", { name: "Start live stream" }).click();
      // Real quote events from the live Binance bookTicker: the quote grid
      // with its labelled cells (scoped — "bid" also appears in the mode
      // note and the currency converter).
      await page
        .getByRole("group", { name: "Live quote" })
        .waitFor({ timeout: 30_000 });
      await page
        .getByRole("group", { name: "Live quote" })
        .getByText("mid")
        .waitFor();
      // The honest mode note — no misleading "waiting for candles".
      await page
        .getByText(/Quotes-only subscription — the platform streams bookTicker/i)
        .waitFor();
      await page.getByRole("button", { name: "Stop stream" }).click();
      await page.getByRole("button", { name: "Start live stream" }).waitFor();
    });
    // Watchlist is a local-only draft.
    await check("SSE: watchlist is an explicitly local-only draft", async () => {
      await page.getByText("local-only draft").waitFor();
      await page.getByText(/platform exposes no watchlist persistence contract/i).waitFor();
    });
  }

  // -- alerts: create -> evaluate -> notification ----------------------- //
  await page.getByLabel("Threshold").fill("60000");
  await page.getByRole("button", { name: "Create rule" }).click();
  await check("alert rule created through the real tool", () =>
    page.getByText(/window 60m · cooldown/).waitFor(),
      "fixture: fault-injected mirror / persisted observations");
  await page.getByRole("button", { name: "Evaluate now" }).click();
  await check("evaluation reports a real trigger", () =>
    page.getByText(/1 triggered/).waitFor(),
      "fixture: fault-injected mirror / persisted observations");
  await shot(page, "05-alerts");

  // -- provider outage + rate limit: honest error envelopes ------------- //
  await check("outage: provider failure or the open circuit is shown honestly", async () => {
    await fetch(`http://127.0.0.1:${mirrorPort}/__test/fault?mode=outage`);
    await page.reload();
    // The platform is honest in two phases: the raw provider failure
    // envelope first, then the circuit breaker state (circuit_open /
    // degraded) once it trips. The UI shows whichever is true — never
    // fabricated data.
    await page
      .getByText(/connection to provider|provider failure|Service Unavailable|circuit_open|degraded/i)
      .first()
      .waitFor({ timeout: 20_000 });
  },
      "fixture: fault-injected mirror / persisted observations");
  await shot(page, "05b-outage");
  await check("recovery: the feed restores after the breaker cooldown", async () => {
    await fetch(`http://127.0.0.1:${mirrorPort}/__test/fault?mode=none`);
    await page.reload();
    // The platform's circuit breaker stays open for ~30 s after tripping
    // (cooldown_seconds=30, failure_threshold=3) — recovery is honest and
    // eventual, not instant.
    await page.getByRole("img", { name: /candlestick chart/i }).waitFor({ timeout: 75_000 });
  },
      "fixture: fault-injected mirror / persisted observations");
  await check("rate limit: a real 429 renders the platform's envelope", async () => {
    await fetch(`http://127.0.0.1:${mirrorPort}/__test/fault?mode=ratelimit`);
    await page.reload();
    await page
      .getByText(/Too many requests|rate limited|429/i)
      .first()
      .waitFor({ timeout: 30_000 });
    await fetch(`http://127.0.0.1:${mirrorPort}/__test/fault?mode=none`);
  },
      "fixture: fault-injected mirror / persisted observations");
  await page.reload();
  // The 429 streak also trips the breaker (3 consecutive failures) —
  // recovery is eventual, same as the outage path.
  await page.getByRole("img", { name: /candlestick chart/i }).waitFor({ timeout: 75_000 });

  // -- research: strategy_research with evidence card ------------------- //
  await page.getByRole("link", { name: "Research" }).click();
  await check("strategy catalog loaded from the platform", async () => {
    // Options inside a closed <select> are hidden to Playwright's text
    // search; assert the control's value and option list instead.
    const select = page.getByLabel("Strategy (catalog)");
    await select.waitFor({ state: "visible" });
    const value = await select.inputValue();
    if (!value) throw new Error("no strategy kind selected");
    const options = await page.locator("#res-kind option").evaluateAll(
      (opts) => opts.map((o) => o.textContent ?? ""),
    );
    if (!options.some((t) => t.includes("trend_following"))) {
      throw new Error(`catalog options were: ${options.join(" | ")}`);
    }
  },
      "fixture: Binance-shaped mirror (deterministic)");
  await page.getByRole("button", { name: "Fetch candles" }).click();
  await check("real candles fetched through the provider", () =>
    page.getByText(/Loaded 120 real candles/).waitFor(),
      "fixture: Binance-shaped mirror (deterministic)");
  await page.getByRole("button", { name: "Run research" }).click();
  await check("evidence card renders a real action", async () => {
    await page.getByText("strategy_research", { exact: true }).waitFor();
    await page.locator(".action-badge").waitFor(); // BUY / SELL / WAIT — real
  },
      "fixture: Binance-shaped mirror (deterministic)");
  await check("no-calibrated-probability note shown verbatim", () =>
    page.getByText(/no calibrated probability is available/i).waitFor(),
      "fixture: Binance-shaped mirror (deterministic)");
  await check("backtest summary from the deterministic engine", () =>
    page.getByText(/Backtest \(same deterministic engine\)/).waitFor(),
      "fixture: Binance-shaped mirror (deterministic)");
  await check("chart shows the strategy's own levels", () =>
    page.getByText(/with levels from the strategy result/).waitFor(),
      "fixture: Binance-shaped mirror (deterministic)");
  await shot(page, "06-research");

  // -- strategy research workflows (Mission 08 §2) ---------------------- //
  if (strategyResearchLive && marketCandlesLive) {
    await check(
      "strategy research: research.strategies compare runs live with sample gating",
      async () => {
        await page
          .getByRole("button", { name: /Compare catalog strategies/i })
          .click();
        // The comparison report renders: per-kind cards with the honest
        // sample verdicts and the descriptive ranking note.
        await page
          .getByText(/Strategy comparison · BTCUSDT/i)
          .waitFor({ timeout: 120_000 });
        await page
          .getByText(/sufficient sample|insufficient sample/i)
          .first()
          .waitFor();
        await page.getByText(/not a recommendation/i).waitFor();
      },
      "fixture: Binance-shaped mirror candles fed to the real deterministic tool",
    );
    await shot(page, "06b-strategy-research");
  } else {
    console.log(
      `     research.strategies ${toolStatus("research.strategies")} / market.candles ${toolStatus("market.candles")} on this build. Strategy research step SKIPPED (needs both: the tool AND a candle source on ONE backend). Named blocker: no single build registers Zhimski's research tools together with Lin's market data.`,
    );
    recordSkip(
      "strategy research: research.strategies compare runs live with sample gating",
      `research.strategies is ${toolStatus("research.strategies")} and market.candles is ${toolStatus("market.candles")} on this build; the journey needs both on ONE backend.`,
    );
  }

  // A REAL chart screenshot generated in the browser itself (canvas with
  // symbol/timeframe text + candles), so tesseract gets a genuine image.
  // Generated once, reused by the chart workflow and the mobile upload step.
  const shotPath = path.join(dbDir, "chart-screenshot.png");
  /** The file id of the chart upload (set when the files workflow runs) —
   *  used by the tenancy step to prove cross-user file isolation. */
  let uploadedFileId = null;
  {
    const chartPng = await page.evaluate(async () => {
      const canvas = document.createElement("canvas");
      canvas.width = 1200;
      canvas.height = 700;
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#131722";
      ctx.fillRect(0, 0, 1200, 700);
      ctx.fillStyle = "#d1d4dc";
      ctx.font = "bold 34px sans-serif";
      ctx.fillText("BTCUSDT · 1h · Binance", 30, 44);
      ctx.font = "22px sans-serif";
      ctx.fillStyle = "#9598a1";
      for (let i = 0; i < 5; i++) {
        const y = 80 + i * 110;
        ctx.fillText(`${65 - i},000`, 1080, y);
        ctx.strokeStyle = "#2a2e39";
        ctx.beginPath();
        ctx.moveTo(0, y + 10);
        ctx.lineTo(1060, y + 10);
        ctx.stroke();
      }
      let base = 430;
      for (let i = 0; i < 24; i++) {
        const up = i % 3 !== 0;
        const spread = 20 + ((i * 37) % 40);
        const open_ = base;
        const close = up ? base + spread : base - spread;
        const cx = 40 + i * 42;
        ctx.strokeStyle = "#9598a1";
        ctx.beginPath();
        ctx.moveTo(cx, Math.min(open_, close) - 14);
        ctx.lineTo(cx, Math.max(open_, close) + 14);
        ctx.stroke();
        ctx.fillStyle = up ? "#26a69a" : "#ef5350";
        ctx.fillRect(cx - 10, Math.min(open_, close), 20, Math.abs(close - open_) || 4);
        base = close - (((i * 13) % 17) - 8);
      }
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
      return new Promise((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.readAsDataURL(blob);
      });
    });
    await writeFileAsync(shotPath, Buffer.from(chartPng.split(",")[1], "base64"));
  }

  // -- chart screenshot workflow (when the tree serves the files API) --- //
  if (filesLive) {
    await page.getByRole("link", { name: "Research" }).click();
    // Quality guidance must be visible BEFORE any file is chosen.
    await check("chart: quality guidance shown before upload", () =>
      page.getByText(/Prepare the screenshot for a useful analysis/i).waitFor());
    const fileInput = page.locator('input[type="file"][accept="image/png,image/jpeg,image/webp"]');
    await fileInput.setInputFiles(shotPath);
    await check("chart: file accepted locally (original preview)", () =>
      page.getByText(/original image, unmodified/i).waitFor());
    await page.getByRole("button", { name: "Upload to the platform" }).click();
    await check("chart: uploaded through the signed file intake (file id + sha256)", async () => {
      await page.getByText(/file fil_[a-z0-9]+/i).waitFor({ timeout: 15_000 });
      await page.getByText(/sha256/i).waitFor();
      // Capture the file id: the tenancy step proves a second user CANNOT
      // read it (404 from the platform's ownership scoping).
      const el = page.getByText(/file fil_[a-z0-9]+/i).first();
      uploadedFileId = (/fil_[a-z0-9]+/i.exec((await el.textContent()) ?? "") ?? [])[0] ?? null;
    });
    await check(
      "chart: vision consent defaults OFF with the routing disclosure (Mission 07 §4)",
      async () => {
        if (chartResearchLive) {
          // Canonical path: the banner states the consent framing — vision
          // is OFF unless the user acts (the button press IS the consent).
          await page
            .getByText(/keeps vision OFF unless you act here/i)
            .waitFor({ timeout: 10_000 });
          await page
            .getByText(/by your consent: running this workflow/i)
            .waitFor();
        } else {
          // Layered path: the explicit opt-in checkbox defaults OFF.
          const consent = page.getByRole("checkbox", {
            name: /Also run vision-model analysis/i,
          });
          await consent.waitFor();
          if (await consent.isChecked()) {
            throw new Error("vision consent must default to OFF (no consent, no routing)");
          }
          await page
            .getByText(/External routing: the image's deterministic facts/i)
            .waitFor();
        }
      },
    );
    await page.getByRole("button", { name: /Analyze \(local extraction first\)/i }).click();
    await check("chart: real tesseract OCR reads the chart text (ground-truth layer)", async () => {
      await page.getByText(/Image facts · ground truth/i).waitFor({ timeout: 30_000 });
      await page.getByText(/Verbatim OCR text/i).waitFor();
      const body = await page.locator("section[aria-label=\"Chart screenshot workflow\"]").textContent();
      if (!/BTCUSDT/.test(body ?? "")) throw new Error("OCR text did not contain BTCUSDT");
    });
    await check("chart: candidates/ambiguity layer honestly gated on this build", async () => {
      // Lin's build registers the file tools but NOT Zhimski's chart tools —
      // the panel must state that prerequisite, never fake a parse.
      await page
        .getByText(/Chart-intelligence parse not available on this platform build/i)
        .waitFor({ timeout: 15_000 });
      // Scoped to the chart panel: the strategy-research panel's honest
      // unavailable note mentions the same branch (strict mode would
      // otherwise see two matches).
      await page
        .getByRole("region", { name: "Chart screenshot workflow" })
        .getByText(/agent\/zhimski-intelligence/i)
        .waitFor();
    });
    await check("chart: analysis saved to the conversation with its boundary", async () => {
      await page.getByRole("button", { name: /Save analysis to conversation/i }).click();
      await page.getByText(/Persistence boundary/i).waitFor({ timeout: 15_000 });
    });
    await shot(page, "06b-chart-workflow");
    if (chartResearchLive) {
      await check("chart research: CANONICAL research.chart workflow runs live", async () => {
        await page.getByRole("button", { name: "Analyse another screenshot" }).click();
        await fileInput.setInputFiles(shotPath);
        await page.getByRole("button", { name: "Upload to the platform" }).click();
        await page.getByText(/file fil_[a-z0-9]+/i).waitFor({ timeout: 15_000 });
        await page.getByRole("button", { name: "Run chart research (canonical)" }).click();
        await page.getByText(/Chart research · canonical workflow/i).waitFor({ timeout: 90_000 });
        await page.getByText(/chart-research-v1/i).waitFor();
      });
      await shot(page, "06b2-canonical-chart-research");
    }

    // -- documents: anchored extraction + real document-research turn -- //
    const csvPath = path.join(dbDir, "candles.csv");
    // "timestamp" is one of Zhimski's dataset.csv accepted aliases — the
    // same file works for document extraction AND (probe-gated) dataset
    // validation.
    const csvRows = ["timestamp,open,high,low,close,volume"];
    for (let i = 0; i < 12; i++) {
      const o = 71234 + i * 10;
      csvRows.push(
        `2026-01-01T${String(i).padStart(2, "0")}:00:00Z,${o},${o + 40},${o - 30},${o + 20},12.5`,
      );
    }
    await writeFileAsync(csvPath, csvRows.join("\n"));

    const docInput = page.locator('input[type="file"][accept*="application/pdf"]');
    await docInput.setInputFiles(csvPath);
    await check("documents: CSV uploaded + row-anchored extraction (ground truth)", async () => {
      await page.getByText(/rows · 1-based row anchors/i).waitFor({ timeout: 20_000 });
      // The value legitimately appears in several cells (open/close of
      // different rows) — any one of them proves the anchored table.
      await page.getByText("71254", { exact: true }).first().waitFor();
    });
    // PDF: generate a REAL PDF in the browser (Chromium print-to-PDF),
    // upload it, verify page-anchored extraction incl. the OCR mark for a
    // scanned-style page.
    const pdfPath = path.join(dbDir, "contract.pdf");
    {
      const pdfPage = await browser.newPage();
      await pdfPage.setContent(
        `<h1>Trading Contract - Moneypulator E2E</h1>
         <p>Leverage: 1:10. Margin: 5 percent.</p>
         <p>Symbol: BTCUSDT. Timeframe: 1h.</p>`,
      );
      const pdfBytes = await pdfPage.pdf({ format: "A4" });
      await pdfPage.close();
      await writeFileAsync(pdfPath, pdfBytes);
    }
    await docInput.setInputFiles(pdfPath);
    await check("documents: PDF uploaded + page-anchored extraction", async () => {
      await page.getByText(/Page 1 ·/i).waitFor({ timeout: 20_000 });
      const body = await page
        .locator('section[aria-label="Document intelligence"]')
        .textContent();
      if (!/Trading Contract - Moneypulator E2E/.test(body ?? "")) {
        throw new Error("PDF text was not extracted");
      }
    });
    if (documentsResearchLive) {
      await check("documents research: CANONICAL documents.research pipeline runs live", async () => {
        await page
          .getByText(/Document research · canonical pipeline/i)
          .waitFor({ timeout: 30_000 });
        await page.getByText(/contract terms/i).waitFor();
        // The formula/verification surfaces render from the pipeline output.
        await page
          .getByText(/sizing gate: (permitted|blocked)/i)
          .waitFor({ timeout: 15_000 });
      });
      await shot(page, "06d2-canonical-documents-research");
    }
    if (aiLive && aiEligible) {
      await page
        .getByLabel("Question about the document")
        .fill("In the uploaded PDF, what leverage is stated, and on which page?");
      await page.getByRole("button", { name: "Ask AI" }).click();
      await check("documents: PDF page-anchored question answered by the real specialist", async () => {
        const answered = page.getByText(
          /Saved to the conversation — reopen it there any time/i,
        );
        try {
          await answered.waitFor({ timeout: 90_000 });
        } catch {
          await shot(page, "06d-pdf-research-retry");
          await page.getByRole("button", { name: "Ask AI" }).click();
          await answered.waitFor({ timeout: 180_000 });
        }
      });
      await shot(page, "06d-pdf-research");
    } else if (aiLive && !aiEligible) {
      recordSkip(
        "documents: PDF page-anchored question answered by the real specialist",
        `platform roster reports no routable free model right now (${aiBlockedDetail}); the anchored document turn is not fabricated`,
      );
    }

    // Back to the CSV: dataset validation (probe-gated) + the row-anchor
    // question.
    await docInput.setInputFiles(csvPath);
    if (datasetLive) {
      await check("documents: CSV validated as an OHLCV dataset (Zhimski tool)", async () => {
        await page.getByRole("button", { name: "Validate dataset" }).waitFor({ timeout: 20_000 });
        await page.getByRole("button", { name: "Validate dataset" }).click();
        await page.getByText(/Dataset validated/i).waitFor({ timeout: 20_000 });
      });
    }

    // NOTE: the CSV document-research live turn was removed deliberately:
    // the PDF step above already covers a real document_research turn with
    // page anchors, and a third consecutive AI turn in one run reliably
    // hits the provider's rate limit (observed live: ai_rate_limited with
    // the platform's honest envelope — which the UI surfaces correctly).
  }

  // -- paper: simulated account + mission lifecycle --------------------- //
  await page.getByRole("link", { name: "Paper" }).click();
  await check("SIMULATED · PAPER labels present", () =>
    page.getByText("SIMULATED · PAPER").first().waitFor(),
      "simulated (paper venue)");
  await page.getByRole("button", { name: "+ New paper account" }).click();
  await page.getByLabel("Label").fill("e2e practice");
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await check("paper account created via the real tool", () =>
    page.getByText("e2e practice").waitFor(),
      "simulated (paper venue)");
  await page.getByRole("button", { name: "+ New mission" }).click();
  await page.getByLabel("Name").fill("E2E trend practice");
  // Mission 07 §4 regression: an invalid mission config is rejected INLINE
  // (exact decimal pre-flight — no request leaves the browser), the form
  // stays open with the actionable error, and correcting it recovers.
  await page.getByLabel("Risk per trade (%)").fill("0");
  await page.getByRole("button", { name: "Create (paused)" }).click();
  await check(
    "mission config: invalid risk is rejected inline with the form kept open",
    async () => {
      await page
        .getByText(/Risk per trade must be greater than 0/i)
        .waitFor({ timeout: 10_000 });
      // The modal is still open — nothing was lost, no request was made.
      await page.getByLabel("Name").waitFor();
    },
  );
  await page.getByLabel("Risk per trade (%)").fill("1");
  await page.getByRole("button", { name: "Create (paused)" }).click();
  await check("mission created paused with honest engine state", async () => {
    await page.getByText("E2E trend practice").waitFor();
    if (paperVenueLive) {
      // Eurelia's build ships the internal PAPER venue AND the real catalog
      // engine: created paused, engine chip reports available (the
      // platform's own engine_available field, rendered verbatim).
      await page.getByText("engine available").waitFor({ timeout: 20_000 });
      await page.getByText(/paused/i).first().waitFor({ timeout: 20_000 });
    } else {
      // Lin's build: no registered engine — the gate text must show.
      await page.getByText("engine not registered").waitFor();
    }
  },
      "simulated (paper venue)");
  await check("execution gate shown verbatim", async () => {
    if (paperVenueLive) {
      // Her build's broker resolution text, verbatim from the platform:
      // "internal PAPER venue (SIMULATED execution; ...)".
      await page.getByText(/internal PAPER venue/i).first().waitFor({ timeout: 20_000 });
    } else {
      await page.getByText(/no demo broker adapter configured/i).first().waitFor();
    }
  },
      "simulated (paper venue)");
  await shot(page, "07-paper-paused");
  // Start vs resume (Mission 09 §3): on builds with demo.mission.start
  // (Eurelia), START transitions to running AND schedules the first worker
  // tick; Lin's build has resume + manual ticks.
  const missionStartLive = toolStatus("demo.mission.start") === "operational";
  if (missionStartLive) {
    await page.getByRole("button", { name: /Start \(worker\)/i }).click();
  } else {
    await page.getByRole("button", { name: "Resume" }).click();
  }
  await check(
    missionStartLive
      ? "mission started (running, worker-scheduled ticks)"
      : "mission resumed (running)",
    () => page.getByText("running", { exact: true }).first().waitFor(),
    "simulated (paper venue)",
  );

  // Emergency stop: the honest fail-closed halt (Mission 09 §3). Platform
  // semantics (Eurelia 42c011c runner): with the stop active, the mission
  // runner HALTS at the next continuation point — the mission pauses with
  // "emergency stop active: mission runner halted by the risk guardian"
  // and a paused mission's tick is a no-op with a recorded reason. Only
  // meaningful where the runner exists (the venue build); elsewhere the
  // tick outcome honestly reports the engine/venue gap and this journey
  // is skipped with its reason.
  if (paperVenueLive) {
    await check("emergency stop: activated with a reason through the real tool", async () => {
      await page.getByRole("button", { name: /Activate emergency stop/i }).click();
      const confirm = page.getByRole("button", { name: /Activate — refuse all demo orders/i });
      // Reason is required — the control refuses to arm without one.
      await confirm.waitFor();
      if (await confirm.isEnabled()) throw new Error("activate must require a reason");
      await page.getByLabel(/Reason \(required\)/i).fill("e2e: verify the fail-closed halt");
      await confirm.click();
      await page
        .getByText(/ACTIVE — all demo order submission refused/i)
        .waitFor({ timeout: 15_000 });
    },
      "simulated (paper venue)");
    // Drive the continuation: the tick completes and the runner HALTS the
    // mission (or the worker's scheduled tick already did — both are the
    // platform's own halt; the state + reason are asserted either way).
    await page.getByRole("button", { name: "Tick once" }).click();
    await check("emergency stop halt: mission paused BY the risk guardian with its exact reason", async () => {
      // The mission card shows the halted state and the guardian's reason.
      await page
        .getByText(/emergency stop active: mission runner halted by the risk guardian/i)
        .waitFor({ timeout: 30_000 });
      await page.getByText("paused", { exact: true }).first().waitFor({ timeout: 10_000 });
      // The tick's own outcome is rendered honestly (skipped: mission is
      // paused, a duplicate, or the pre-halt decision — all truthful).
      await page.getByText(/Last tick outcome/i).waitFor({ timeout: 20_000 });
    },
      "simulated (paper venue)");
    await shot(page, "07b-emergency-stop-halt");
    await check("emergency stop: cleared through the real tool", async () => {
      await page.getByRole("button", { name: /Clear emergency stop/i }).click();
      await page.getByText("inactive").waitFor({ timeout: 15_000 });
    },
      "simulated (paper venue)");
    // The halt paused the mission — resume it (the safety control is not
    // a cancel) and take one honest post-clear tick.
    await page.getByRole("button", { name: "Resume" }).click();
    await page.getByText("running", { exact: true }).first().waitFor({ timeout: 10_000 });
    await page.getByRole("button", { name: "Tick once" }).click();
    await check("post-clear tick: honest outcome from the venue", async () => {
      await page.getByText(/Last tick outcome/i).waitFor({ timeout: 20_000 });
      // Honest outcomes, all truthful: an order_id was produced, the
      // platform's skipped_reason, OR the idempotent duplicate (the same
      // closed candle — the platform returns the recorded outcome instead
      // of double-executing).
      await page
        .getByText(/^order_id$|skipped_reason$|duplicate$/)
        .first()
        .waitFor();
    },
      "simulated (paper venue)");
    // Stale market data (Mission 10 §3 negative): freeze the mirror's
    // candle window six hours in the past. The FIRST tick on the frozen
    // window is captured as evidence (candidate-defect check: the platform
    // has a future-skew guard but no staleness bound — see the report);
    // the SECOND tick must be an honest duplicate: the same closed candle
    // is never double-executed, and a frozen window cannot drive further
    // new executions.
    await fetch(`http://127.0.0.1:${mirrorPort}/__test/fault?mode=stale`);
    await page.getByRole("button", { name: "Tick once" }).click();
    await page.getByLabel("Last tick outcome").waitFor({ timeout: 20_000 });
    await page.waitForTimeout(1_500);
    await page.getByRole("button", { name: "Tick once" }).click();
    await check("stale data: repeated ticks are honest duplicates — a frozen window drives no new execution", async () => {
      const section = page.getByLabel("Last tick outcome");
      await section.waitFor({ timeout: 20_000 });
      await section.getByText("duplicate").waitFor({ timeout: 10_000 });
    },
      "fixture: stale mirror window (frozen 6h in the past)");
    await fetch(`http://127.0.0.1:${mirrorPort}/__test/fault?mode=none`);
  } else {
    await page.getByRole("button", { name: "Tick once" }).click();
    await page.waitForTimeout(600);
  }
  await page.getByRole("button", { name: "Pause" }).click();
  await check("mission paused again", () =>
    page.getByText("paused", { exact: true }).first().waitFor(),
      "simulated (paper venue)");
  await page.getByRole("button", { name: "Cancel" }).click();
  await check("mission cancelled (terminal state)", () =>
    page.getByText("completed", { exact: true }).first().waitFor(),
      "simulated (paper venue)");
  await shot(page, "08-paper-lifecycle");

  // -- notifications: the alert created a platform notification -------- //
  await page.getByRole("link", { name: "Notifications" }).click();
  await check("alert trigger notification delivered", () =>
    page.getByText("Alert triggered").first().waitFor());
  await shot(page, "09-notifications");

  // -- responsive + a11y: mobile viewports, reduced motion, keyboard ---- //
  await page.getByRole("link", { name: "Market" }).click();
  await page.getByRole("img", { name: /candlestick chart/i }).waitFor();

  // Drawing tool in a real browser: place a local level draft.
  await check("chart: local level drawing places and is labelled", async () => {
    await page.getByRole("button", { name: /Level/ }).click();
    await page.locator("svg[role=img]").first().click({ position: { x: 500, y: 150 } });
    await page.getByText(/your level/).waitFor();
    await page.getByText(/not synced/i).first().waitFor();
  });

  // Keyboard operability in a real browser: focus + pan/zoom keys.
  await check("chart: keyboard pan/zoom works without errors", async () => {
    const svg = page.locator("svg[role=img]").first();
    await svg.focus();
    await page.keyboard.press("ArrowLeft");
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("ArrowUp");
    await page.keyboard.press("-");
    await page.keyboard.press("Home");
    await svg.waitFor(); // still rendered, no crash
  });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(400);
  await check("mobile 390x844: bottom navigation rail renders", async () => {
    const railDirection = await page.evaluate(() =>
      getComputedStyle(document.querySelector(".rail")).flexDirection,
    );
    if (railDirection !== "row") throw new Error(`rail direction was ${railDirection}`);
  });
  await check("mobile 390x844: chart still renders", () =>
    page.getByRole("img", { name: /candlestick chart/i }).waitFor());
  await shot(page, "10-mobile-market");

  // Smaller Android viewport.
  await page.setViewportSize({ width: 360, height: 640 });
  await page.waitForTimeout(400);
  await check("mobile 360x640: navigation stays usable", async () => {
    const rail = await page.evaluate(() => {
      const el = document.querySelector(".rail");
      return {
        direction: getComputedStyle(el).flexDirection,
        scrollable: el.scrollWidth > el.clientWidth,
      };
    });
    if (rail.direction !== "row") throw new Error(`rail direction was ${rail.direction}`);
    if (!rail.scrollable) throw new Error("expected horizontally scrollable rail");
  });
  await check("mobile 360x640: chart still renders", () =>
    page.getByRole("img", { name: /candlestick chart/i }).waitFor());
  await shot(page, "10b-mobile-360");

  // Reduced motion: the app must honour the OS setting.
  await check("reduced motion: animations disabled", async () => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    const speed = await page.evaluate(() =>
      getComputedStyle(document.documentElement).getPropertyValue("--speed").trim(),
    );
    if (speed !== "0ms") throw new Error(`--speed was ${speed}`);
    const spin = await page.evaluate(() => {
      const el = document.querySelector(".spinner");
      return el ? getComputedStyle(el).animationName : "none";
    });
    if (spin !== "none") throw new Error(`spinner animation was ${spin}`);
    await page.emulateMedia({ reducedMotion: "no-preference" });
  });

  // 430×932 (large phones): the third mandated mobile viewport.
  await page.setViewportSize({ width: 430, height: 932 });
  await check("mobile 430x932: navigation + chart render", async () => {
    await page.getByRole("navigation", { name: "Main navigation" }).waitFor();
    await page.getByRole("img", { name: /candlestick chart/i }).waitFor({ timeout: 20_000 });
  });
  if (filesLive) {
    // Mobile upload (Mission 06 §7): the file input is reachable and the
    // selection works on a small screen.
    await check("mobile 430x932: chart screenshot selection works", async () => {
      await page.getByRole("link", { name: "Research" }).click();
      const mobileInput = page.locator(
        'input[type="file"][accept="image/png,image/jpeg,image/webp"]',
      );
      await mobileInput.setInputFiles(shotPath);
      await page.getByText(/original image, unmodified/i).waitFor({ timeout: 15_000 });
    });
  }
  await check("mobile: nav touch targets are at least 44px tall", async () => {
    const heights = await page.locator(".rail a").evaluateAll((els) =>
      els.map((el) => Math.round(el.getBoundingClientRect().height)),
    );
    if (heights.length === 0) throw new Error("no nav items found");
    const tooSmall = heights.filter((h) => h < 44);
    if (tooSmall.length > 0) throw new Error(`nav items under 44px: ${tooSmall.join(", ")}`);
  });
  await check("mobile 360x640: no horizontal overflow", async () => {
    await page.setViewportSize({ width: 360, height: 640 });
    await page.waitForTimeout(300);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    if (overflow > 1) throw new Error(`horizontal overflow: ${overflow}px`);
  });

  await page.setViewportSize({ width: 1280, height: 800 });

  // -- reload: persisted history restores ------------------------------- //
  await page.getByRole("link", { name: "Conversation", exact: true }).click();
  await page.reload();
  await check("history persists after reload (math answer)", () =>
    page.getByText("2500", { exact: true }).waitFor());

  // -- partial provenance: the stored AI turn renders what the platform
  //    persists and states plainly what it does NOT (Mission 07 §3). ---- //
  if (aiLive) {
    await check(
      "historical provenance: stored turn renders summary + the not-persisted note",
      async () => {
        // Reload the thread: a fresh GET /messages fires on hydrate
        // (captured for the wire-level proof below) and the stored record
        // renders from server-persisted metadata. (Clicking the already-
        // selected conversation is a no-op — no refetch fires.)
        const messagesResponsePromise = page.waitForResponse(
          (r) => r.url().includes("/messages") && r.status() === 200,
          { timeout: 30_000 },
        );
        await page.reload();
        const messagesResponse = await messagesResponsePromise;
        // Wire-level proof: the persisted specialist_evidence carries the
        // CANONICAL keys (a live turn may honestly have empty lists — the
        // keys are the contract; emptiness renders as empty, never
        // fabricated).
        const body = await messagesResponse.json();
        const stored = (body.items ?? []).find(
          (m) => m.role === "assistant" && m.metadata?.specialist_evidence,
        );
        if (!stored) {
          throw new Error(
            "no stored assistant message carries specialist_evidence metadata",
          );
        }
        let persistedHasContent = false;
        for (const ev of Object.values(stored.metadata.specialist_evidence)) {
          if (!ev || !Array.isArray(ev.observed_facts)) {
            throw new Error(
              "persisted specialist_evidence lacks the canonical observed_facts array",
            );
          }
          if (
            ev.observed_facts.length > 0 ||
            (ev.deterministic_calculations ?? []).length > 0
          ) {
            persistedHasContent = true;
          }
        }
        // The provenance detail starts COLLAPSED; expand it.
        await page.getByRole("button", { name: /Show agent activity/i }).first().click();
        // The summary-only note is the honest statement that per-specialist
        // detail is NOT persisted in the thread — never rendered as an
        // empty/complete record.
        await page.getByText(/turn summary only/i).first().waitFor({ timeout: 20_000 });
        await page.getByText(/per-specialist answers/i).first().waitFor();
        // Mission 08 regression (UI): the persisted-evidence block renders;
        // when the persisted lists carry content, their lines are VISIBLE.
        const persistedSummary = page.getByText(/Persisted evidence/i).first();
        await persistedSummary.waitFor({ timeout: 20_000 });
        await persistedSummary.click();
        if (persistedHasContent) {
          await page
            .locator(".prov-block li", { hasText: /^(observed|deterministic):/i })
            .first()
            .waitFor({ timeout: 10_000 });
        }
      },
    );
  }

  // -- tenancy: a second account sees NOTHING of the first (Mission 07 §3) //
  await check("second account: isolation of conversations and paper data", async () => {
    const user2 = await api("POST", "/users", { username: "e2e_isolated", role: "user" }, BOOTSTRAP_TOKEN);
    const key2 = await api(
      "POST",
      "/auth/api-keys",
      { user_id: user2.id, label: "e2e isolation" },
      BOOTSTRAP_TOKEN,
    );
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page2 = await ctx.newPage();
    page2.setDefaultTimeout(20_000);
    await page2.goto(FRONTEND_URL);
    await page2.getByLabel("API key").fill(key2.token);
    await page2.getByRole("button", { name: "Sign in" }).click();
    await page2.getByRole("navigation", { name: "Main navigation" }).waitFor();
    await page2.getByText("e2e_isolated").first().waitFor();
    // Conversations: user 2 has none of user 1's threads.
    await page2.getByText("E2E smoke conversation").waitFor({ state: "detached", timeout: 10_000 });
    // Paper accounts/missions: none of user 1's either.
    await page2.getByRole("link", { name: "Paper" }).click();
    await page2.getByText("e2e practice").waitFor({ state: "detached", timeout: 10_000 });
    await page2.getByText("E2E trend practice").waitFor({ state: "detached", timeout: 10_000 });
    // Files (Mission 10 §3 negative): user 2's own list is EMPTY, and a
    // direct read of user 1's uploaded file must not return the content.
    // The exact refusal depends on the build's route surface: a build with
    // a per-file GET route answers 401/403/404 (ownership-scoped); a build
    // with no per-file GET route at all (Lin: upload/list/purge only)
    // answers 405 method-not-allowed — an even stronger isolation (there
    // is no read API to leak through). Any 2xx means the content leaked.
    if (uploadedFileId) {
      const ownList = await fetch(`${BACKEND_URL}/api/v1/files`, {
        headers: { Authorization: `Bearer ${key2.token}` },
      }).then((r) => (r.ok ? r.json() : null));
      const ownIds = (ownList?.items ?? ownList ?? []).map((f) => f.file_id ?? f.id);
      if (ownIds.some((id) => id === uploadedFileId)) {
        throw new Error("user 2's file list contains user 1's file — isolation broken");
      }
      const crossRead = await fetch(`${BACKEND_URL}/api/v1/files/${uploadedFileId}`, {
        headers: { Authorization: `Bearer ${key2.token}` },
      });
      if (crossRead.status >= 200 && crossRead.status < 300) {
        throw new Error(
          `cross-user file read returned ${crossRead.status} — the file content LEAKED across users`,
        );
      }
    }
    // Sign user 2 out and clean up the context.
    await page2.getByRole("button", { name: "Sign out" }).click();
    await page2.getByRole("button", { name: "Sign in" }).waitFor();
    await ctx.close();
  });

  // -- revoked API key: the honest forced sign-out (Mission 07 §3) ------- //
  await check("revoked API key: new sign-ins refused honestly; the live session survives (its own credential)", async () => {
    const user3 = await api("POST", "/users", { username: "e2e_revoked", role: "user" }, BOOTSTRAP_TOKEN);
    const key3 = await api(
      "POST",
      "/auth/api-keys",
      { user_id: user3.id, label: "e2e revocation" },
      BOOTSTRAP_TOKEN,
    );
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page3 = await ctx.newPage();
    page3.setDefaultTimeout(20_000);
    await page3.goto(FRONTEND_URL);
    await page3.getByLabel("API key").fill(key3.token);
    await page3.getByRole("button", { name: "Sign in" }).click();
    await page3.getByRole("navigation", { name: "Main navigation" }).waitFor();
    // Revoke the underlying key server-side — via the OWNER's own
    // credential (self-revocation, the real user path; the admin-token
    // path diverges across peer builds and is not this journey's point).
    // Sessions are SEPARATE credentials: the already-minted session keeps
    // working — that truth is asserted, not hidden.
    await api("DELETE", `/auth/api-keys/${key3.key_id}`, undefined, key3.token);
    await page3.getByRole("link", { name: "Memory" }).click();
    await page3.getByText(/memor/i).first().waitFor({ timeout: 15_000 });
    // Sign out, then try to sign in AGAIN with the revoked key: the
    // platform refuses with its honest 401 envelope.
    await page3.getByRole("button", { name: "Sign out" }).click();
    await page3.getByRole("button", { name: "Sign in" }).waitFor();
    await page3.getByLabel("API key").fill(key3.token);
    await page3.getByRole("button", { name: "Sign in" }).click();
    await page3
      .getByText(/Check that the key is valid and has not been revoked/i)
      .waitFor({ timeout: 15_000 });
    await page3.getByText(/no longer valid/i).first().waitFor();
    await ctx.close();
  });

  // -- server unavailable: the honest error state, then recovery --------- //
  await check("server unavailable: honest error, never fabricated data", async () => {
    // The harness records every child in start(); find the uvicorn process.
    const be = children.find((c) => c.spawnargs?.some((a) => String(a).includes("uvicorn")));
    if (!be) throw new Error("backend child not found by the harness");
    be.kill("SIGTERM");
    // Wait for the port to actually CLOSE (uvicorn shuts down gracefully;
    // a fetch against a dying server could still succeed and no error
    // would ever surface).
    let down = false;
    for (let i = 0; i < 40 && !down; i++) {
      await new Promise((r) => setTimeout(r, 500));
      try {
        await fetch(`${BACKEND_URL}/health/live`, { signal: AbortSignal.timeout(800) });
      } catch {
        down = true;
      }
    }
    if (!down) throw new Error("backend did not close its port after SIGTERM");
    await page.getByRole("link", { name: "Market" }).click();
    // The UI must surface the failure honestly. Through the dev/preview
    // proxy a dead backend surfaces as a proxied 500 (not a browser
    // network error), so the exact sentence depends on the proxy — what is
    // INVARIANT and asserted here: an error surface renders and NO
    // fabricated chart or quotes appear.
    await page.getByRole("alert").first().waitFor({ timeout: 20_000 });
    const chartWhileDown = await page
      .getByRole("img", { name: /candlestick chart/i })
      .count();
    if (chartWhileDown > 0) {
      throw new Error("candle chart rendered while the platform was down — fabricated data");
    }
    await shot(page, "11b-server-unavailable");
  });
  await check("server recovery: the same database serves the restored UI", async () => {
    // Restart the SAME backend on the SAME database (state survives).
    start(
      "backend-restart",
      BACKEND_PYTHON,
      ["-m", "uvicorn", "moneypulator.app:create_app", "--factory", "--port", String(BACKEND_PORT)],
      {
        MONEYPULATOR_DATABASE_URL: dbUrl,
        MONEYPULATOR_BOOTSTRAP_ADMIN_TOKEN: BOOTSTRAP_TOKEN,
        MONEYPULATOR_LOG_LEVEL: "warning",
        MONEYPULATOR_MARKET_DATA_PROVIDER: "binance",
        MONEYPULATOR_MARKET_DATA_BASE_URL: `http://127.0.0.1:${mirrorPort}`,
        ...brokerEnv,
      },
      BACKEND_DIR,
    );
    await waitReady(`${BACKEND_URL}/health/live`, 30_000);
    // Navigate to the conversation route FIRST: a reload restores the
    // current route, and the math answer lives in the thread.
    await page.getByRole("link", { name: "Conversation", exact: true }).click();
    try {
      await page.reload();
    } catch (reloadErr) {
      // Diagnose harness infra at the moment of failure: is the frontend
      // server still alive? Which child exited?
      const ps = capture("ps", ["-eo", "pid,ppid,etimes,cmd"]) ?? "(ps failed)";
      const viteLines = ps.split("\n").filter((l) => /vite|node/.test(l)).slice(0, 12);
      const childStates = children.map(
        (c) => `${c.spawnargs?.[0] ?? "?"} exitCode=${c.exitCode} signalCode=${c.signalCode}`,
      );
      throw new Error(
        `page.reload failed (${String(reloadErr).slice(0, 200)}) | frontend port check: ${viteLines.join(" || ")} | children: ${childStates.join(" ; ")}`,
      );
    }
    await page.getByText("2500", { exact: true }).waitFor({ timeout: 20_000 });
  });

  // -- sign out: server-side session revocation ------------------------ //
  await page.getByRole("button", { name: "Sign out" }).click();
  await check("back on the login screen after sign-out", () =>
    page.getByRole("button", { name: "Sign in" }).waitFor());
  await shot(page, "11-signed-out");

  await browser.close();

  console.log("6/8  stopping services…");
  await new Promise((resolve) => mirror.close(resolve));
  for (const child of children) killTree(child, "SIGTERM");
  await Promise.all(
    children.map(
      (child) =>
        new Promise((resolve) => {
          if (child.exitCode !== null) return resolve();
          const timer = setTimeout(() => {
            killTree(child, "SIGKILL");
            resolve();
          }, 5_000);
          child.on("exit", () => {
            clearTimeout(timer);
            resolve();
          });
        }),
    ),
  );

  console.log("7/8  result:");
  const passed = report.steps.filter((st) => st.status === "passed").length;
  const skipped = report.steps.filter((st) => st.status === "skipped").length;
  report.summary = {
    passed,
    failed: failures.length,
    skipped,
    total: report.steps.length,
    exit_code: null,
  };
  if (failures.length > 0) {
    console.error(
      `      SMOKE FAILED — ${failures.length} step(s) failed` +
        (skipped ? `, ${skipped} skipped (reasons in the report)` : ""),
    );
    process.exitCode = 1;
  } else {
    console.log(
      `      SMOKE PASSED — all ${passed} steps green` +
        (skipped ? ` (${skipped} skipped with recorded reasons)` : "") +
        " (market data from the deterministic mirror; SSE/AI/OCR live where served)",
    );
  }

  console.log(`8/8  screenshots: ${SHOT_DIR}`);
  await writeReport(process.exitCode ?? 0);
  // Keep the run database for debugging when steps failed; remove it only
  // after a fully green run (or when E2E_KEEP_DB is set).
  if (process.env.E2E_KEEP_DB !== "1" && failures.length === 0) {
    rmSync(dbDir, { recursive: true, force: true });
  } else {
    console.log(`      run database kept for debugging: ${dbDir}`);
  }
  process.exit(process.exitCode ?? 0);
}

// LAST-RESORT safety nets: an unhandled rejection or uncaught exception
// TERMINATES node WITHOUT running the main().finally() teardown — the
// services would be orphaned holding their ports (observed live: the next
// run then booted against a dead-run backend and failed auth). These
// handlers guarantee the whole process GROUP dies on any exit path.
process.on("unhandledRejection", (err) => {
  console.error("smoke: unhandled rejection (harness bug or provider stall):", err);
  for (const child of children) killTree(child, "SIGKILL");
  process.exitCode = 1;
});
process.on("uncaughtException", (err) => {
  console.error("smoke: uncaught exception:", err);
  for (const child of children) killTree(child, "SIGKILL");
  process.exitCode = 1;
});

main()
  .catch((err) => {
    console.error("smoke run crashed:", err);
    report.steps.push({
      name: "harness",
      status: "failed",
      classification: "harness",
      detail: String(err).slice(0, 600),
    });
    process.exitCode = 1;
  })
  .finally(() => {
    // Crash path: main's own teardown never ran. Close the browser, then
    // hard-kill the service children and exit — a dev server that ignores
    // SIGTERM must never hang the harness (its stdio pipes keep node alive).
    (async () => {
      try {
        await globalThis.__e2eBrowser?.close();
      } catch {
        /* already closed */
      }
      for (const child of children) killTree(child, "SIGKILL");
      try {
        await writeReport(process.exitCode ?? 1);
      } catch {
        /* the report is best-effort on the crash path */
      }
      process.exit(process.exitCode ?? 0);
    })();
  });
