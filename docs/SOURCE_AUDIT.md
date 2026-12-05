# Source audit

Audit of the target repository before and after adding Project 4. Date: 2026-12-05. Machine: Windows 11, Python 3.12 (Project 4 venv),
Node 24.14, Docker 29.8.

## Repository and branch

| Item | Value |
|---|---|
| Repository | `Obaiz1/signalspend-ai` (local clone) |
| Base commit | `9c5f41520124f497aa7808d00aec7ee1d654398f` — "Delete ATTRIBUTION.md" (`main`) |
| Work branch | `feat/project4-video-publishing` (local only, not pushed) |
| Rule | All new work lives in `project4/`. Nothing outside it is changed (checked with `git diff --stat 9c5f415 -- . ':!project4'`, see TEST_EVIDENCE) |

## What already exists (inspected)

- Root: `backend/` (`src/ads_optimizer/`: analytics, data, optimisation, ML, Spark benchmarks, commerce, AI,
  hosting), `frontend/` (Next.js app: `/overview`, `/campaigns`, `/data`, `/budget`, `/models`, `/lab`,
  `/commerce`, `/assistant`, `/methodology`), `docs/` (source audit, API inventory, test baseline, risks, design
  system, UI journeys, deployment, limitations, evidence), `scripts/`, `pyproject.toml`, `requirements.lock.txt`,
  root `package.json`.
- Existing frontend stack (from `frontend/package.json`): Next.js **16.4.3**, React 19.3.1, Tailwind 4.3.3,
  ESLint 10.13.0, Playwright 1.62.1.
- `frontend/proxy.ts`: public-demo switch or owner Basic auth in hosted mode. It is **not** per-user
  authentication, so Project 4 does not reuse it.
- `frontend/vercel.json`: rewrites `/api/v1/*` to a Python serverless function. Its snapshot workspace and small
  upload limits are unsuitable for videos and for a worker that must run with the browser closed, so Project 4
  does not route through it.
- `frontend/AGENTS.md` (committed) is a block that `next dev` writes. It warns that Next.js 16 differs from older
  versions. Project 4's `frontend/AGENTS.md` is the same generated block; `next dev` recreates it, so it is committed.

## Reused (as ideas and conventions, not imports)

| From the existing app | How Project 4 uses it |
|---|---|
| Next.js 16 + React 19 + TypeScript, FastAPI + pytest, Playwright | Same stack families, separate lock files and versions (`project4/frontend` uses Next **16.5.0**) |
| Design-token approach (CSS variables, dark/light) | New token set in `frontend/app/globals.css` (DESIGN_SYSTEM.md) |
| Typed API client, responsive shell, honest status labels, evidence-based docs | Re-implemented for the publishing domain |

Not reused: the shared demo workspace, Basic auth, serverless snapshot storage, and every KPI/ML/Spark module.
Project 4 imports nothing from `backend/` or `frontend/`.

## Baseline of the existing app (run before any Project 4 change was committed)

| Check | Command (repo root) | Result |
|---|---|---|
| Backend tests | `python -m pytest -q` | **199 passed, 11 failed, 1 skipped** (3 min 38 s) |
| Lint | `ruff check .` | All checks passed |
| Frontend check | `cd frontend && npm run check` | Pass (tsc + eslint) |
| Frontend build | `cd frontend && npm run build` | First run **fails**: `SecurityFatalError: Your version of Next.js is affected by a known security vulnerability`. Second run succeeds |

The 11 baseline failures are in `test_ai.py` (1), `test_benchmarks.py` (3, Spark/JVM process handling),
`test_commerce.py` (1) and `test_serverless.py` (6). They concern Windows process groups, POSIX-only behaviour and
SQLite file locking, not anything Project 4 touches. The repo README states "201 passed (9 Windows-only
environment failures, 1 skipped)"; the run here differs because two Spark benchmark tests are timing-sensitive.

## Same checks after Project 4

| Check | Result |
|---|---|
| Backend tests | **201 passed, 9 failed, 1 skipped**. All 9 failures are in the baseline's list of 11; the two Spark tests passed this time. No new failure |
| Lint | All checks passed |
| Frontend check | Pass |
| Frontend build | Same as baseline: the advisory check fails the first run, the retry succeeds |

## Discrepancies and advisories found

1. **Next.js 16.4.3 security advisory (existing app).** `next build` reports a known vulnerability for 16.4.3.
   Project 4 uses 16.5.0, which builds cleanly. Upgrading the existing app is recommended, but its lock file was
   **not** changed: the master prompt forbids upgrading existing lock files without the owner's approval.
2. README test counts are historical; the baseline above is the fresh local result.
3. Root `.gitignore` does not cover Project 4 runtime data, so `project4/.gitignore` ignores `.data/`, `.env`,
   sample media, test results, logs and dumps.
