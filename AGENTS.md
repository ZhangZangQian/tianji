# Agent Instructions

Tianji is an intelligent operations agent that packages a Python control plane
with a React workbench frontend and a separate Python-only in-cluster Executor.

## Source Roots

### `src/tianji_ops_agent/` — Python Backend (70 files)

The control plane backend. All Python source lives here.

| Subpackage | Responsibility |
|---|---|
| `adapters/` | External system integrations — Prometheus, Loki, cluster gateway, change evidence HTTP adapters |
| `agent/` | Core agent runtime, tool composition, middleware, budget control, checkpoints, contracts |
| `api/` | FastAPI application factory and route modules (chat, admin, alerts, approvals, management) |
| `approvals/` | Approval checkpoint service and resume logic |
| `domain/` | Domain models and event reducer |
| `evidence/` | Evidence store and redaction for audit trails |
| `executor/` | Executor client, sandbox management, Kubernetes job submission, runtime |
| `i18n/` | Internationalization catalog (en-US, zh-CN) |
| `incidents/` | Incident service (Alertmanager ingestion) |
| `pilot/` | Kind cluster pilot support utilities |
| `sessions/` | Conversation session service and storage |
| `skills/` | Skills registry, package service, and admin |
| `storage/` | PostgreSQL repositories and connection management |
| `tools/` | Tool gateway, built-in tools, policy enforcement, shell security |
| `web/` | Static workbench dist serving (built from `web/`) |

**Hot files** (frequently changed): `agent/runtime.py`, `storage/repositories.py`,
`sessions/service.py`, `api/app.py`, `tools/gateway.py`.

### `web/src/` — React/TypeScript Frontend (57 files)

The workbench UI built with React, TypeScript, Ant Design, and Vite.

| Directory | Responsibility |
|---|---|
| `app/` | Application shell, router, providers, theme (Ant Design), error boundaries, layout |
| `entities/` | Domain entity models (agent-event, approval, conversation, evidence, executor, operation, run, skill) |
| `features/` | Feature modules with isolated UI and logic (approval-decision, auth-session, cancel-run, create-conversation, executor-administration, run-stream, send-message, skill-administration) |
| `pages/` | Route-level page components (admin, approvals, incidents, operations, sessions, workspace) |
| `shared/` | Cross-cutting utilities (api client, auth, config, i18n, test helpers, UI primitives) |

**Hot files** (frequently changed): `pages/workspace/WorkspacePage.tsx`,
`pages/workspace/ui/RunContextRail.tsx`, `entities/agent-event/model/workspace-reducer.ts`.

## Test Layout

Tests are Python (`tests/`) and co-located by type:

- `tests/unit/` — Unit tests mirroring `src/tianji_ops_agent/` structure
- `tests/integration/` — Integration tests (API endpoints, PostgreSQL repositories)
- `tests/contract/` — Contract tests (tool interfaces, observability adapters)
- `tests/evals/` — Evaluation tests

Frontend tests live alongside or adjacent to `web/src/` sources (`.test.tsx`/`.test.ts`).

## Validation Commands

```bash
# Backend
uv run pytest                              # All Python tests
uv run pytest tests/unit/                  # Unit tests only
uv run pytest tests/contract/              # Contract tests

# Frontend
cd web && npm run typecheck                # TypeScript type checking
cd web && npm run lint                     # ESLint
cd web && npm test                         # Vitest
cd web && npm run build                    # Production build
```

## Key Constraints

- The workbench build (`cd web && npm run build`) emits to `src/tianji_ops_agent/web/dist`.
  Uvicorn serves this at `/`. Rebuild after changing `web/` sources.
- Python 3.12 or 3.13 required. Use `uv` for dependency management.
- Database migrations live in `migrations/` and run automatically on startup.
- The `DESIGN.md` at the repo root defines the Ant Design visual contract for the frontend.
- Cross-cutting changes (backend API + frontend) should update both `src/tianji_ops_agent/api/`
  and the corresponding `web/src/features/` or `web/src/entities/` module.
