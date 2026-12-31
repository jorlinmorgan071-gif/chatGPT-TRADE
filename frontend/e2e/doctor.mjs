/**
 * Doctor — reproducible environment check for the frontend and the E2E
 * harness (Mission 07: "a missing tool or editable install is an
 * environment failure to repair, not a reason to alter tests").
 *
 * Checks, each with an actionable message on failure:
 *   1. Node version (>= 18 — fetch/structuredClone/Playwright requirement)
 *   2. Frontend dependencies installed (node_modules + vitest resolvable)
 *   3. Playwright Chromium browser installed
 *   4. E2E backend worktree (when E2E_BACKEND_DIR is set): directory
 *      exists, E2E_PYTHON runs, moneypulator imports FROM THAT DIRECTORY
 *      (a user-venv editable install of a DIFFERENT tree would silently
 *      shadow it — this is exactly the failure mode the doctor catches),
 *      and the worktree's git identity (branch/commit/dirty) is printed.
 *
 * Exit 0 = environment reproducible; exit 1 = repair needed (messages say how).
 *
 * Run: npm run doctor   (or: node e2e/doctor.mjs)
 */
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import process from "node:process";

const FRONTEND_DIR = path.resolve(import.meta.dirname, "..");
const REPO_ROOT = path.resolve(FRONTEND_DIR, "..");

let failures = 0;
const ok = (msg) => console.log(`  ✓ ${msg}`);
const fail = (msg, fix) => {
  failures += 1;
  console.error(`  ✗ ${msg}`);
  if (fix) console.error(`    fix: ${fix}`);
};

console.log("morgaen frontend doctor");
console.log(`  frontend dir: ${FRONTEND_DIR}`);

// 1. Node version.
const [major] = process.versions.node.split(".").map(Number);
if (major >= 18) ok(`node ${process.versions.node}`);
else fail(`node ${process.versions.node} is too old (need >= 18)`, "install Node 18+ (nvm install 20)");

// 2. Frontend dependencies.
if (existsSync(path.join(FRONTEND_DIR, "node_modules", "vitest"))) {
  ok("frontend dependencies installed (vitest present)");
} else {
  fail("frontend dependencies are not installed", `cd frontend && npm install`);
}

// 3. Playwright Chromium browser actually downloaded (executable present).
const pwProbe = spawnSync(
  process.execPath,
  ["-e", "const {chromium}=require('playwright');console.log(chromium.executablePath())"],
  { cwd: FRONTEND_DIR, encoding: "utf8", timeout: 30_000 },
);
if (pwProbe.status !== 0) {
  fail(
    "playwright is not importable from the frontend",
    "cd frontend && npm install",
  );
} else {
  const exe = pwProbe.stdout.trim();
  if (existsSync(exe)) {
    ok(`playwright chromium installed (${exe})`);
  } else {
    fail(
      `playwright chromium executable is missing: ${exe}`,
      "cd frontend && npx playwright install chromium",
    );
  }
}

// 4. E2E backend worktree (only when the harness would use one).
const backendDir = process.env.E2E_BACKEND_DIR;
if (backendDir) {
  const py = process.env.E2E_PYTHON ?? "python";
  console.log(`  E2E backend: ${backendDir}`);
  if (!existsSync(backendDir)) {
    fail("E2E_BACKEND_DIR does not exist", `create/point at the platform worktree: ${backendDir}`);
  } else {
    const gitHead = spawnSync("git", ["rev-parse", "HEAD"], { cwd: backendDir, encoding: "utf8" });
    if (gitHead.status === 0) {
      const dirty = spawnSync("git", ["status", "--porcelain"], { cwd: backendDir, encoding: "utf8" });
      const branch = spawnSync("git", ["rev-parse", "--abbrev-ref", "HEAD"], { cwd: backendDir, encoding: "utf8" });
      const isDirty = dirty.status === 0 && dirty.stdout.trim() !== "";
      ok(`candidate git identity: ${branch.stdout.trim()} @ ${gitHead.stdout.trim()}${isDirty ? " (DIRTY)" : " (clean)"}`);
      if (process.env.E2E_PROFILE === "unified" && isDirty) {
        fail(
          "unified profile requires a CLEAN candidate worktree",
          "commit or stash changes in the candidate worktree (a unified green result must be reproducible from the committed tree)",
        );
      }
    } else {
      fail("E2E_BACKEND_DIR is not a git worktree", "point at a proper platform worktree");
    }
    // The import must resolve INSIDE the candidate dir — a user-venv
    // editable install of a different tree silently shadows it.
    const probe = spawnSync(
      py,
      ["-c", "import moneypulator,sys;print(moneypulator.__file__)"],
      { cwd: backendDir, encoding: "utf8", timeout: 30_000 },
    );
    if (probe.status !== 0) {
      fail(
        `E2E_PYTHON (${py}) cannot import moneypulator`,
        `create the candidate venv and install: cd ${backendDir} && python -m venv .venv && .venv/bin/pip install -e ".[dev]" — then set E2E_PYTHON=${backendDir}/.venv/bin/python`,
      );
    } else {
      const resolved = probe.stdout.trim();
      const inside = resolved.startsWith(path.resolve(backendDir));
      if (inside) {
        ok(`moneypulator imports from the candidate tree (${resolved})`);
      } else {
        fail(
          `moneypulator resolves OUTSIDE the candidate: ${resolved}`,
          `a user-venv editable install is shadowing the candidate — reinstall from the worktree: ${py} -m pip install -e "${backendDir}" (or unset the shadowing venv from PATH)`,
        );
      }
    }
  }
} else {
  console.log("  E2E_BACKEND_DIR not set — backend checks skipped (harness will use this repo's tree).");
}

console.log("");
if (failures === 0) {
  console.log("doctor: environment OK — gates are reproducible.");
  process.exit(0);
}
console.error(`doctor: ${failures} problem(s) to repair before running gates.`);
process.exit(1);
