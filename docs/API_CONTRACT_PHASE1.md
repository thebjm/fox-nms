# API Contract — Phase 1 (Shell)

## 1) Purpose and scope

This document describes the **current Phase 1 API shell** as implemented in source. It is not a specification of planned or future functionality. The Phase 1 API provides health/readiness/metrics and OpenAPI documentation only; there is no tenant-scoped API surface, no authentication/authorization dependencies, and no database integration in the implemented routes.

## 2) Endpoint inventory

Source: `backend/app/main.py` (FastAPI app with CORS middleware allowing only `GET`, `docs_url="/api/docs"`, `openapi_url="/api/openapi.json"`, `redoc_url=None`). Configuration from `backend/app/config.py`.

| Method | Path | Purpose | Response type/content | Config / notes | Source |
| :-- | :-- | :-- | :-- | :-- | :-- |
| `GET` | `/healthz` | Liveness/health check | `application/json` → `{"status": "ok", "service": "api", "version": "<api_version>"}` | `version` from `settings.api_version` (default `0.1.0-phase1`, env `API_VERSION`) | `backend/app/main.py:39-41` |
| `GET` | `/readyz` | Readiness check | `application/json` → `{"status": "ready", "version": "<api_version>", "checks": {"config": "ok"}}` | `version` from `settings.api_version`. `checks.config` is hardcoded to `"ok"`. | `backend/app/main.py:44-50` |
| `GET` | `/api/v1/health` | Versioned health endpoint consumed by frontend | `application/json` → `{"status": "ok", "api_version": "v1", "app_version": "<api_version>"}` | `api_version` is hardcoded to `"v1"`. `app_version` from `settings.api_version`. | `backend/app/main.py:62-68` |
| `GET` | `/metrics` | Prometheus-style metrics | `text/plain` (Prometheus text format) | Emits `# HELP nms_api_info ...` and `nms_api_info{app_version="<api_version>"} 1` | `backend/app/main.py:53-59` |
| `GET` | `/api/docs` | Swagger UI | HTML (FastAPI docs) | Enabled via `docs_url="/api/docs"` | `backend/app/main.py:16-23` |
| `GET` | `/api/openapi.json` | OpenAPI schema | JSON | Enabled via `openapi_url="/api/openapi.json"`. Tests assert `info.version == settings.api_version` and presence of `/api/v1/health`. | `backend/app/main.py:16-23`, `backend/tests/test_health.py:55-60` |

**Response examples (verified):**

Example 1 — `GET /healthz`:
```json
{"status": "ok", "service": "api", "version": "0.1.0-phase1"}
```

Example 2 — `GET /readyz`:
```json
{"status": "ready", "version": "0.1.0-phase1", "checks": {"config": "ok"}}
```

Example 3 — `GET /api/v1/health`:
```json
{"status": "ok", "api_version": "v1", "app_version": "0.1.0-phase1"}
```

Metrics example (format, illustrative):
```
# HELP nms_api_info NMS API build info.
# TYPE nms_api_info gauge
nms_api_info{app_version="0.1.0-phase1"} 1
```

*Note:* The version values shown (`0.1.0-phase1`) are illustrative defaults from `API_VERSION` in `backend/app/config.py` (default `0.1.0-phase1`). Actual values depend on the environment configuration.

**Notes:** The three health/readiness endpoints return JSON. `/metrics` returns Prometheus-style plain text. `/api/docs` and `/api/openapi.json` are documentation endpoints (HTML/JSON). These are distinct categories.

## 3) Frontend integration

Source: `frontend/src/api/client.ts`, `frontend/src/pages/Health.tsx`, `frontend/src/pages/Health.test.tsx`.

### API client (`frontend/src/api/client.ts`)
```ts
export interface ApiHealth {
  status: string;
  api_version: string;
  app_version: string;
}

export async function getApiHealth(): Promise<ApiHealth> {
  const r = await fetch("/api/v1/health");
  if (!r.ok) {
    throw new Error(`health ${r.status}`);
  }
  return (await r.json()) as ApiHealth;
}
```
- **Method/path:** `GET /api/v1/health` (relative URL)
- **Proxy behavior:** Verified in `frontend/vite.config.ts` (Phase 1). Vite dev server proxies `/api` to `process.env.VITE_PROXY_TARGET ?? "http://api-dev:8000"` with `changeOrigin: true` and **no path rewrite** (so `/api/v1/health` is forwarded to the target as `/api/v1/health`).
- **Error handling:** If `!r.ok`, throws `Error(\`health ${r.status}\`)`. Otherwise returns parsed JSON cast to `ApiHealth`.

### Component (`frontend/src/pages/Health.tsx`)
```ts
export default function Health() {
  const [body, setBody] = useState<string>("loading…");

  useEffect(() => {
    let cancelled = false;
    getApiHealth()
      .then((h) => {
        if (!cancelled) {
          setBody(`API: ${h.status} (${h.app_version})`);
        }
      })
      .catch((e: unknown) => {
        if (!cancelled) {
          setBody(`API unreachable: ${e instanceof Error ? e.message : String(e)}`);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return <section data-testid="api-health">{body}</section>;
}
```
- Renders API status and `app_version` on success.
- Renders `"API unreachable: ..."` on error (includes error message).

### Frontend tests (`frontend/src/pages/Health.test.tsx`)
- Mocks `fetch` and asserts call to `/api/v1/health` with mocked response `{ status: "ok", api_version: "v1", app_version: "0.1.0-phase1" }` → renders `"API: ok (0.1.0-phase1)"`.
- Tests error case → renders content containing `/unreachable/i`.

## 4) Configuration

Source: `backend/app/config.py`.

```python
@dataclass(frozen=True)
class Settings:
    app_env: str = os.environ.get("APP_ENV", "dev")
    api_version: str = os.environ.get("API_VERSION", "0.1.0-phase1")
    cors_origins: tuple = tuple(
        o.strip()
        for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",")
        if o.strip()
    )
```

- **`API_VERSION`**: Single source of truth for the served application version. Default `"0.1.0-phase1"` (illustrative). Used by all health/metrics/docs responses as `app_version`/`version` where applicable.
- **`app_env`**: Read from `APP_ENV` (default `"dev"`). Not directly surfaced in the inspected routes.
- **`CORS_ORIGINS`**: Parsed from comma-separated string, default `"http://localhost:5173"`. Stripped and filtered for empty strings.

**CORS middleware behavior (`backend/app/main.py:29-36`):**
```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_methods=["GET"],
    allow_headers=["*"],
)
```
- `allow_methods=["GET"]` is a CORS middleware setting that restricts which HTTP methods are allowed in cross-origin requests by the CORS policy. This is **not** authentication, authorization, or general application-level access control.
- `allow_headers` is `"*"`.
- Origins come from `settings.cors_origins`.

**Version distinction:** The application version is `app_version`/`version` from `API_VERSION`. The API path uses `/api/v1/...` and the versioned health response includes `api_version: "v1"` (hardcoded). These are distinct concepts.

## 5) Authentication, authorization, and database integration

Source: `backend/app/main.py`, `backend/app/deps.py`.

- **Authentication/authorization:** No authentication or authorization dependencies are visible in the inspected routes. No auth schemes, dependencies, or guards are implemented in `backend/app/main.py`. The CORS `allow_methods=["GET"]` setting does not provide authentication or authorization.
- **Database integration:** `backend/app/deps.py` contains `db_not_wired()` which raises `HTTPException(status_code=503, detail="database not wired in Phase 1 shell")`. The module docstring states: "The database is intentionally NOT wired in Phase 1 (Stage 11 RLS / set_tenant unapproved). Any future tenant-scoped dependency must raise through an approved gate instead of reaching this stub." **None of the currently inspected routes invoke `db_not_wired()`**; no database clients, connection pools, or tenant-scoped queries are present in `backend/app/main.py` or other inspected app files, so no route returns 503 as a result of this helper in the current implementation.
- **Distinction:** Current Phase 1 behavior is a shell with no DB/auth. This must not be interpreted as implying database-enforced controls; those are explicitly not implemented and the stub indicates DB access is not wired.

## 6) Testing references

### Backend tests (`backend/tests/test_health.py`)
- Uses `fastapi.testclient.TestClient` against `app.main.app`. No database/network access.
- `EXPECTED_VERSION = os.environ.get("API_VERSION", "0.1.0-phase1")`
- `test_healthz()`: GET `/healthz` → 200, JSON equals `{"status": "ok", "service": "api", "version": EXPECTED_VERSION}`
- `test_readyz()`: GET `/readyz` → 200, JSON equals `{"status": "ready", "version": EXPECTED_VERSION, "checks": {"config": "ok"}}`
- `test_metrics()`: GET `/metrics` → 200, content-type contains `text/plain`, body contains `nms_api_info{app_version="{EXPECTED_VERSION}"} 1`
- `test_api_v1_health()`: GET `/api/v1/health` → 200, JSON equals `{"status": "ok", "api_version": "v1", "app_version": EXPECTED_VERSION}`
- `test_docs_and_openapi_version()`: GET `/api/docs` → 200, GET `/api/openapi.json` → 200, spec `info.version == EXPECTED_VERSION`, and `"/api/v1/health"` present in `paths`

### Frontend tests (`frontend/src/pages/Health.test.tsx`)
- Uses Vitest + React Testing Library, mocks `fetch`, stubs globals with `vi.stubGlobal`.
- Asserts call to `/api/v1/health`, renders `"API: ok (0.1.0-phase1)"` on success, renders error containing `/unreachable/i` on failure.

## 7) Known limitations

- **Frontend scope:** Only `/api/v1/health` is consumed by the frontend (`frontend/src/api/client.ts`). Other backend endpoints (`/healthz`, `/readyz`, `/metrics`) have no observed frontend usage.
- **Error schema:** No standardized error schema is defined in the inspected backend routes; frontend only checks `r.ok` and throws generic errors. Error response shapes are not specified in source.
- **Auth/DB:** No authentication, authorization, or database integration is implemented. The DB dependency is stubbed with a 503 path (`db_not_wired()`).
- **CORS:** Only `GET` methods allowed; this is a Phase 1 restriction visible in source.
- **Unknowns:** Proxy configuration details beyond the source comment were not fully inspected. No inference is made about future behavior.

## 8) Contract maintenance

- **Sync requirement:** Changes to endpoint paths, response models, configuration (`API_VERSION`, `CORS_ORIGINS`), or frontend API types/interfaces must be reflected in:
  - Backend implementation (`backend/app/main.py`, `backend/app/config.py`)
  - Backend tests (`backend/tests/test_health.py`)
  - Frontend API client and types (`frontend/src/api/client.ts`)
  - Frontend component/tests as needed (`frontend/src/pages/Health.tsx`, `frontend/src/pages/Health.test.tsx`)
- **Source of truth:** Use source code as the authority. Update this document to match verified changes. Mark unknowns rather than guessing.
- **Scope discipline:** Do not describe future features as implemented. Distinguish Phase 1 shell behavior from planned architecture.
