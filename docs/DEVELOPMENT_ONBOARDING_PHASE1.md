# Development Onboarding — Phase 1 (Shell)

## 1) Project overview and current Phase 1 scope

This is the NMS Phase 1 application shell. Current scope (from source):
- **Backend:** FastAPI API shell with health/readiness/metrics and OpenAPI docs only (`backend/app/main.py`). No tenant-scoped endpoints, no authentication/authorization, no database integration wired.
- **Frontend:** React + TypeScript + Vite SPA that calls only `/api/v1/health` (`frontend/src/api/client.ts`, `frontend/src/pages/Health.tsx`).
- **Database:** Not wired in Phase 1. `backend/app/deps.py` provides `db_not_wired()` (raises HTTP 503) as a stub.
- **Stage 12:** Remains blocked (R-PROV-01 OPEN / NOT VERIFIED). Migrations 01–11 frozen, Migration 12 must not execute, `db/scripts/iso-schema-prepare.sh` pre-mutation blocker unchanged. No DB/catalog inspection or schema preparation authorized.

See also: [`docs/API_CONTRACT_PHASE1.md`](API_CONTRACT_PHASE1.md), [`docs/ARCHITECTURE.md`](ARCHITECTURE.md).

## 2) Repository layout

| Path | Responsibility |
| :-- | :-- |
| `backend/` | FastAPI app (`backend/app/`), tests (`backend/tests/`), packaging (`backend/pyproject.toml`), container (`backend/Dockerfile`) |
| `frontend/` | React/TS/Vite app (`frontend/src/`), build/test config (`frontend/package.json`, `vite.config.ts`, `tsconfig.json`), container (`frontend/Dockerfile`) |
| `docs/` | Architecture, design, decision records, API contracts, onboarding docs |
| `db/` | Migrations, scripts, tests (migrations 01–11 frozen; Migration 12 not executed) |
| `docker-compose.*.yml` | Various compose files for different environments |
| `automation/` | Automation-related files (untracked in current state) |

## 3) Prerequisites (from source only)

**Backend (`backend/pyproject.toml`):**
- Python `>=3.12`
- Dependencies: `fastapi>=0.115,<0.117`, `uvicorn[standard]>=0.30,<0.35`
- Optional test deps: `httpx>=0.27`, `pytest>=8`

**Frontend (`frontend/package.json`):**
- Node.js (version not specified in package.json; use environment-appropriate version)
- Dependencies/devDependencies as listed in `frontend/package.json` (React 18, Vite 5, Vitest 2, TypeScript 5.6, etc.)

No database, containers, or specific external services are required to run the Phase 1 shell as implemented.

## 4) Frontend development workflow

**Available scripts (`frontend/package.json`):**
| Script | Command | Notes |
| :-- | :-- | :-- |
| `dev` | `vite --host 0.0.0.0 --port 5173` | Dev server |
| `build` | `tsc && vite build` | Type-check and build |
| `test` | `vitest --run` | Run tests once |
| `preview` | `vite preview --port 5173` | Preview built app |

**Workflow (static):**
1. Install dependencies in `frontend/`. `frontend/package-lock.json` exists; `npm ci` uses the lockfile (do **not** execute commands), while `npm install` may update it.
2. Run dev server or build/test as needed. The frontend calls `/api/v1/health` relatively (Vite dev server proxies `/api` per `frontend/vite.config.ts` with no path rewrite).
3. Only `/api/v1/health` is consumed by the current frontend.

## 5) Backend development workflow

**Configuration (`backend/app/config.py`):**
- `API_VERSION` (default `0.1.0-phase1`) — application version
- `APP_ENV` (default `dev`)
- `CORS_ORIGINS` (default `http://localhost:5173`) — comma-separated, parsed to tuple

**Running (from source):**
- App defined in `backend/app/main.py` as `app` (FastAPI). The suggested invocation `uvicorn app.main:app` is a conventional FastAPI entrypoint, not explicitly configured in project scripts/entrypoints (the `backend/Dockerfile` uses `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]`).
- No database setup required for Phase 1 shell.
- CORS allows only `GET` from configured origins.

**Available tests:** `backend/tests/test_health.py` (ASGI tests via `TestClient`, no DB/network).

## 6) API health endpoints and docs

See [`docs/API_CONTRACT_PHASE1.md`](API_CONTRACT_PHASE1.md) for full details.

Quick reference (Phase 1):
- `GET /healthz` (JSON)
- `GET /readyz` (JSON)
- `GET /api/v1/health` (JSON, consumed by frontend)
- `GET /metrics` (Prometheus text)
- `GET /api/docs` (Swagger UI)
- `GET /api/openapi.json` (OpenAPI schema)

## 7) Existing test locations and commands

| Area | Location | Command (from config) | Notes |
| :-- | :-- | :-- | :-- |
| Backend | `backend/tests/test_health.py` | Run via pytest per environment. Dependencies from `[project.optional-dependencies].test`: `httpx>=0.27`, `pytest>=8` (install with e.g. `pip install -e ".[test]"` — do not execute commands). | No DB/network; uses `TestClient`. Version from `API_VERSION`. |
| Frontend | `frontend/src/pages/Health.test.tsx` | `npm test` (runs `vitest --run`) | Mocks `fetch`, tests success and error states. |

Do not run tests/validation commands as part of onboarding steps without explicit authorization.

## 8) Configuration guidance (safe)

- Set `API_VERSION` to control served version (default `0.1.0-phase1`).
- Set `CORS_ORIGINS` as comma-separated origins for CORS (default `http://localhost:5173`).
- Set `APP_ENV` as needed (default `dev`).
- **Do not** commit secrets. No database credentials are required for Phase 1 shell.
- Backend CORS only allows `GET` methods.

## 9) Common troubleshooting

| Issue | Possible cause | Suggested check (read-only) |
| :-- | :-- | :-- |
| Frontend can't reach API | CORS/proxy misconfiguration | Check `CORS_ORIGINS`, Vite proxy setup, backend running on expected host/port |
| Health shows wrong version | `API_VERSION` not set | Check env/default in `backend/app/config.py` |
| 503 from DB-related code | DB not wired | Expected in Phase 1 if code paths call `db_not_wired()` (currently no routes do) |

## 10) Current limitations and boundaries

- **No DB integration:** Database is not wired. `db_not_wired()` exists as stub only.
- **No auth:** No authentication/authorization implemented.
- **Minimal API surface:** Only health/readiness/metrics/docs endpoints.
- **Frontend scope:** Only `/api/v1/health` consumed.
- **Stage 12 blocked:** R-PROV-01 OPEN / NOT VERIFIED. Migrations 01–11 frozen, Migration 12 blocked, pre-mutation blocker unchanged. No DB/catalog inspection or schema preparation authorized.
- **Frozen areas:** Do not modify `db/migrations/01–11`, `db/scripts/iso-schema-prepare.sh`, or related Stage 12 protected files.

## Links
- [API Contract Phase 1](API_CONTRACT_PHASE1.md)
- [Architecture](ARCHITECTURE.md)
- [Product Requirements](PRODUCT_REQUIREMENTS.md)
