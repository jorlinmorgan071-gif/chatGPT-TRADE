# Mission 06 — Phase 0: red-CLI recovery record

**Date:** 2026-12-31 · **Agent:** Zhimski · **Branch:** `agent/zhimski-intelligence`
**HEAD at capture:** `25eca0ba5e1439fb6d3847c6402c9d8a497903c4` (remote verified equal)

## 1. Exact red evidence (captured before any fix)

Working directory `/home/z/projects/mani/chatGPT-TRADE`, branch
`agent/zhimski-intelligence`, clean tree, local HEAD == remote HEAD
(`25eca0b`). Runtime: Python 3.12.16 (`/home/z/.venv/bin/python`).

| Command | Exit | Output (verbatim head) |
|---|---|---|
| `ruff check src tests alembic` | command not found | `/bin/bash: line 1: ruff: command not found` |
| `mypy` | command not found | `/bin/bash: line 1: mypy: command not found` |
| `python -m pytest tests/ -q` | **4** | `ImportError while loading conftest …/tests/conftest.py … ModuleNotFoundError: No module named 'moneypulator'` |

Frontend `node_modules` intact (`vite` binary present); `tesseract 5.5.0`
present. The venv had lost **every project package** (the editable
`moneypulator` install and all dev tools) while retaining unrelated
transitive packages.

## 2. Root cause (diagnosed, not guessed)

The z.ai sandbox was **recycled between missions**: `/home/z/.venv` was
rebuilt from the base image, wiping `pip install -e ".[dev]"` (and
`ruff`/`mypy`/`pytest` entry points) and the optional intake dependencies.
The failure class is **environment configuration**, not lint, types, tests,
build, worker or provider adapters: the committed tree at `25eca0b` is
unchanged (clean status, same SHA as the Mission 05 handoff, which was
green: 865 passed + 4 skipped). No code change can fix a missing
interpreter package — the honest fix is environment restoration, then
gates re-proven from the committed tree.

## 3. Recovery actions (environment only, no code edits)

```
pip install -e ".[dev]"
pip install pytesseract openpyxl python-docx pypdf pypdfium2 matplotlib pillow
```

(frontend `npm install` not needed — `node_modules` intact).

## 4. Proof of green (all against the exact committed tree `25eca0b`)

Backend, run **twice consecutively** after recovery:

| Gate | Exit | Result |
|---|---|---|
| `ruff check src tests alembic` | 0 | All checks passed! |
| `mypy` | 0 | no issues found in 117 source files |
| `python -m pytest tests/ -q` (run 1) | 0 | 865 passed + 4 skipped |
| `python -m pytest tests/ -q` (run 2) | 0 | 865 passed + 4 skipped |

Frontend (`frontend/`): `npx eslint src` 0 · `npx tsc --noEmit` 0 ·
`npx vitest run` 0 (48/48) · `npx vite build` 0.

## 5. Conclusion

The red CLI was fully reproduced (`ruff`/`mypy` command-not-found;
`pytest` exit 4 with `ModuleNotFoundError`), root-caused to the sandbox
environment recycle, fixed by dependency restoration, and proven green
from the untouched committed tree — backend twice consecutively and all
frontend gates. This record is itself the recovery artifact; it is
committed so the recovery is reproducible from the tree (the gate
commands, exit codes and counts above re-run from this tree).
