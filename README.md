# Forge

Forge is an open-source, self-hostable AI-native software development platform that turns business intent into governed, auditable code. It reproduces the 8090.ai Software Factory pipeline locally: Requirements, Blueprints, Work Orders, Multi-Agent Execution, and Validation, all grounded in a persistent knowledge graph.

The pipeline runs end to end on commodity hardware with local LLMs (Ollama), local durable workflow execution (Temporal), and a self-hosted Postgres+pgvector knowledge graph. No external API keys are required.

## Architecture Overview

Forge moves work through seven core modules plus a comparator benchmark. Every step is recorded in the knowledge graph, traced through OpenTelemetry and Langfuse, and mirrored into an immutable audit log.

```
Business Intent (PRD)
        |
        v
 [Requirements]      Requirement entity in the knowledge graph
        |
        v
 [Blueprints]        Feature Node hierarchy (LLM-driven, human-approved)
        |
        v
 [Work Orders]       Codebase-aware tasks (files to touch, plan, criteria)
        |
        v
 [Execution]         Orchestrator -> Workers -> Reviewer -> Diff
                      (Gitleaks pre-flight -> LangGraph -> OpenHands sandbox -> Temporal durability)
        |
        v
 [Validation]        Tests + SAST + Playwright QA -> pass or fail
        |
        v
 [Feedback Loop]     Failures become new Work Orders linked to the original Feature Node
        |
        v
 [Governance]        Cross-cutting: every step traced in Langfuse, OTel, and the audit log
```

The seven core modules plus benchmark:

1. **Requirements** accepts a markdown PRD with structured fields (goals, non-goals, success metrics, constraints) and stores it as the root entity in the knowledge graph.
2. **Blueprints** uses LlamaIndex feature extraction against an approved Requirement to produce a Feature Node tree. Each node has a status lifecycle (proposed, approved, in_progress, done, rejected). Human-in-the-loop approval is implemented with LangGraph `interrupt()`.
3. **Work Orders** are codebase-aware tasks generated from approved Feature Nodes. Each Work Order carries an implementation plan, acceptance criteria, and a `files_to_touch` list informed by tree-sitter codebase indexing and pgvector semantic search.
4. **Execution** runs a LangGraph supervisor/worker/reviewer graph inside a Temporal workflow. A Gitleaks pre-flight node blocks on detected secrets. Workers use qwen2.5-coder via the OpenHands SDK in a Docker sandbox. The reviewer uses deepseek-r1 for self-critique.
5. **Validation** runs unit and integration tests (pytest, vitest), type checks and lint (ruff, tsc, eslint), deterministic SAST (Bandit for Python, ESLint security rules for TypeScript), and Playwright QA. Any failure creates a follow-up Work Order linked back to the originating Feature Node.
6. **Governance** is the cross-cutting audit layer. Every entity mutation writes an append-only `audit_events` row. OpenTelemetry roots a span per HTTP request and propagates a trace ID via the `X-Forge-Trace-Id` response header. Approval gates require human sign-off before Work Orders execute against protected branches. The `forge_app` database role has UPDATE and DELETE revoked on `audit_events`, enforcing immutability at the database level.
7. **Multiplayer** provides real-time collaborative editing through Yjs documents synced over a y-websocket server. Live cursors, presence, and threaded comments are available in the PRD editor and blueprint views.
8. **Benchmark** is the M8 comparator. Three fixed tasks (CRUD app, feature addition, bugfix regression) exercise the full pipeline end to end and emit a comparison report covering traceability, code quality, coordination overhead, auditability, and cost.

## Tech Stack

**Backend:** FastAPI, SQLAlchemy 2.0, asyncpg, Pydantic v2, Alembic, Temporal Python SDK, LangGraph, langgraph-supervisor, langchain-litellm, LiteLLM, LlamaIndex, tree-sitter with tree-sitter-language-pack, OpenHands SDK 1.31.0, Gitleaks, Bandit, Playwright, Langfuse, OpenTelemetry, ypy-websocket, y-py, websockets.

**Datastore:** PostgreSQL 17 with the pgvector extension. The same Postgres instance backs Temporal persistence and the Forge knowledge graph.

**Frontend:** Next.js 16 (App Router), React 19, Tailwind CSS 4, TanStack Query, Yjs with y-websocket and y-protocols, react-markdown, Vitest, Testing Library.

**Infrastructure:** Docker Compose, Temporal server 1.24.2 with the Temporal Web UI, optional Huly stack (CockroachDB, Redpanda, Elasticsearch, MinIO) behind the `huly` profile, shared Ollama and Langfuse services.

## Prerequisites

- Python 3.12 (the backend `requires-python` pins `>=3.12,<3.13`)
- Node.js v25 or newer (for Next.js 16 and the frontend toolchain)
- Docker with the Compose plugin
- Ollama running locally on port 11434 with these models pulled:
  - `qwen2.5:32b` (orchestrator)
  - `qwen2.5-coder` (worker)
  - `deepseek-r1` (reviewer)
  - `nomic-embed-text` (embeddings)
- A running Langfuse instance on port 3000 (shared, not started by Forge Compose)
- `uv` for Python environment management
- `npm` for frontend dependency management

Set `OLLAMA_CONTEXT_LENGTH=32768` globally before starting Forge. The Ollama default of 4096 is insufficient for agent workloads.

## Setup

### 1. Start infrastructure services

From the `forge/` directory:

```bash
docker compose up -d
```

This starts the default profile services:

- `forge-postgres` (PostgreSQL 17 with pgvector) on host port 5433
- `temporal` (Temporal server) on host port 7233
- `temporal-ui` (Temporal Web UI) on host port 8080

The Huly stack is gated behind the `huly` profile and is not started by default. To start it (requires roughly 6 GB of free RAM):

```bash
docker compose --profile huly up -d
```

When the Huly stack is not started, Forge falls back to a lightweight `task_tracking` table in Forge Postgres and a Next.js TaskBoard component.

The `docker/postgres/init.sql` script runs on first start. It creates the pgvector extension, the full knowledge graph schema, the append-only audit log, the `code_chunks` index table, the `task_tracking` fallback table, the `approval_gates` configuration table, and a least-privilege `forge_app` role.

### 2. Apply database migrations

The FastAPI backend runs idempotent schema migrations on startup via `forge/db_migrations.py`. Migrations add M6 governance columns and tables (commit hash tracking, approval gates, audit metadata indexes) to an already running Forge Postgres without a destructive recreate. If the database is unreachable at startup, migrations are skipped and the health check surfaces the issue.

### 3. Install and run the backend

```bash
cd forge/backend
uv sync
uv run uvicorn forge.api:app --host 0.0.0.0 --port 3100 --reload
```

The backend connects to Forge Postgres as the `forge_app` role (least privilege). It connects as the `forge` admin role only for DDL migrations.

### 4. Install and run the frontend

```bash
cd forge/frontend
npm install
npm run dev
```

By default Next.js serves the dev server on port 3000. Forge runs it on port 3101 (see the configuration in `forge/backend/forge/config.py` and your environment). Set `PORT=3101` or run `npm run dev -- -p 3101` to match the configured `frontend_origin` of `http://localhost:3101`.

### 5. Environment variables

Forge settings are loaded from environment variables prefixed with `FORGE_` (and an optional `.env` file in the backend directory). Key variables:

- `FORGE_API_PORT` (default 3100)
- `FORGE_FRONTEND_ORIGIN` (default `http://localhost:3101`)
- `FORGE_DB_USER`, `FORGE_DB_PASSWORD`, `FORGE_DB_HOST`, `FORGE_DB_PORT`, `FORGE_DB_NAME` (defaults: `forge_app` / `forge_app` / `localhost` / 5433 / `forge`)
- `FORGE_DB_ADMIN_USER`, `FORGE_DB_ADMIN_PASSWORD` (defaults: `forge` / `forge`, used for DDL migrations)
- `FORGE_OLLAMA_BASE_URL` (default `http://localhost:11434`)
- `OLLAMA_CONTEXT_LENGTH=32768` (set globally, not Forge prefixed)
- `FORGE_MODEL_ORCHESTRATOR` (default `qwen2.5:32b`)
- `FORGE_MODEL_WORKER` (default `qwen2.5-coder`)
- `FORGE_MODEL_REVIEWER` (default `deepseek-r1`)
- `FORGE_MODEL_EMBEDDING` (default `nomic-embed-text`)
- `FORGE_TEMPORAL_ADDRESS` (default `localhost:7233`)
- `FORGE_TEMPORAL_NAMESPACE` (default `default`)
- `FORGE_LANGFUSE_HOST` (default `http://127.0.0.1:3000`, use IPv4 to avoid an orphaned IPv6 listener on this host)
- `FORGE_LANGFUSE_PUBLIC_KEY` (default `pk-lf-lorax-demo`)
- `FORGE_LANGFUSE_SECRET_KEY` (default `sk-lf-lorax-demo`)
- `FORGE_HULY_ENABLED` (default `false`)
- `FORGE_HULY_URL` (default `http://localhost:8087`)
- `FORGE_USE_DOCKER_SANDBOX` (default `false`, set `true` for production to use OpenHands DockerWorkspace sandboxing)

## Running the Application

Once infrastructure, backend, and frontend are up, the services listen on:

| Service | Host port | Notes |
| --- | --- | --- |
| Forge API (FastAPI) | 3100 | Auto-generated OpenAPI docs at `/docs`, health check at `/health` |
| Forge Web (Next.js) | 3101 | App Router UI for PMs, engineers, QA, and auditors |
| Yjs WebSocket server | 3103 | Real-time collaboration transport (y-websocket) |
| Temporal gRPC | 7233 | Durable workflow engine |
| Temporal Web UI | 8080 | Workflow monitoring |
| Forge Postgres | 5433 | Knowledge graph, pgvector, audit log, Temporal persistence |
| Ollama | 11434 | Shared local LLM inference (must already be running) |
| Langfuse | 3000 | Shared LLM observability (must already be running) |

The Forge API registers the following routers under `/api`: `requirements`, `feature_nodes`, `work_orders`, `agent_runs`, `validation`, `audit`, `task_tracking`, `indexing`, `trace`, `approval_gates`, `comments`, and `benchmark`. See `forge/backend/forge/api/__init__.py` for the canonical list.

## Testing

### Backend tests

The backend test suite lives in `forge/backend/tests/` and contains 19 test modules covering requirements, work orders, execution, validation, the audit layer, the benchmark runner, codebase indexing, collaboration, gitleaks pre-flight, secret redaction, Huly mirroring, task tracking reconciliation, LLM cost tracking, and infrastructure setup.

```bash
cd forge/backend
uv run pytest tests/ -v
```

Tests that call the real Ollama LLM are marked `live_llm` and take roughly 60 to 90 seconds per call. To skip them:

```bash
uv run pytest tests/ -v -m "not live_llm"
```

### Frontend tests

The frontend test suite lives in `forge/frontend/src/components/__tests__/` and contains 31 Vitest spec files covering every component, including the collaboration components (editor, presence bar, comment list, PRD editor), validation dashboards, audit visualizations, and approval gates.

```bash
cd forge/frontend
npm run test
```

### Type check and lint

```bash
# Backend
cd forge/backend
uv run ruff check .
uv run ruff format --check .

# Frontend
cd forge/frontend
npm run typecheck
npm run lint
```

### Static application security testing (SAST)

The Forge validation pipeline runs Bandit (Python) and ESLint security rules (TypeScript) as deterministic, authoritative scanners. To run them locally:

```bash
# Python SAST
cd forge/backend
uv run bandit -r forge -x tests

# Frontend SAST
cd forge/frontend
npm run lint
```

The LLM reviewer (deepseek-r1) is a first-line check only. It is a distilled model, not a frontier model, and is not authoritative for security findings.

## API Documentation

FastAPI auto-generates interactive API documentation. With the backend running on port 3100:

- Swagger UI: `http://localhost:3100/docs`
- ReDoc: `http://localhost:3100/redoc`
- OpenAPI JSON: `http://localhost:3100/openapi.json`

The schema is derived from the Pydantic v2 models in `forge/backend/forge/api/*_schemas.py`.

## Benchmark

The M8 comparator benchmark exercises the full Forge pipeline end to end against three fixed tasks defined in `forge/backend/forge/benchmark/tasks/`:

1. **task-1-crud-app** (category `crud_app`, VAL-BENCH-013): build a CRUD app from a one-paragraph PRD.
2. **task-2-feature-addition** (category `feature_addition`, VAL-BENCH-014): add a feature to an existing repo.
3. **task-3-bugfix-regression** (category `bugfix_regression`, VAL-BENCH-015): fix a bug and add a regression test.

Each task ships with a task definition (`*.json`) and a pre-baked diff (`*.diff`) for deterministic mode. The runner exercises every pipeline stage (Requirement, FeatureNode, WorkOrder, AgentRun, ValidationResult) and records wall-clock time, token cost, LLM call count, sub-task count, reviewer iterations, coordination time, execution time, human interventions, trace chain completeness, and audit event count.

### Running the benchmark

Deterministic mode (default, no Ollama calls):

```bash
# List the three fixed task definitions
curl http://localhost:3100/api/benchmark/tasks

# Run a single task deterministically
curl -X POST http://localhost:3100/api/benchmark/run \
  -H "Content-Type: application/json" \
  -d '{"task_id": "task-1-crud-app", "actor": "benchmark", "skip_llm": true}'

# List run results
curl http://localhost:3100/api/benchmark/results

# Generate the comparison report (defaults to the latest run per task)
curl -X POST http://localhost:3100/api/benchmark/report \
  -H "Content-Type: application/json" \
  -d '{"output_filename": "report.md"}'

# Download the report
curl http://localhost:3100/api/benchmark/report-file?filename=report.md
```

Live mode (invokes the real LangGraph execution graph via Ollama):

```bash
curl -X POST http://localhost:3100/api/benchmark/run \
  -H "Content-Type: application/json" \
  -d '{"task_id": "task-1-crud-app", "actor": "benchmark", "skip_llm": false, "use_temporal": true}'
```

The comparison report covers the five required dimensions (requirement traceability, code quality, agent coordination overhead, auditability, and cost) and is written to `forge/benchmark/results/`.

### Benchmark API endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/benchmark/tasks` | List the three fixed task definitions |
| POST | `/api/benchmark/run` | Execute a benchmark task end to end |
| GET | `/api/benchmark/results` | List benchmark run results (optional `task_id` filter) |
| GET | `/api/benchmark/results/{run_id}` | Retrieve a single run result |
| POST | `/api/benchmark/report` | Generate the comparison report |
| GET | `/api/benchmark/report-file` | Download the generated report file |

## Repository Structure

```
forge/
├── docker-compose.yml          # Default profile: forge-postgres, temporal, temporal-ui
├── docker/
│   ├── postgres/init.sql       # pgvector, schema, audit log, task_tracking, forge_app role
│   ├── temporal/config.yaml    # Temporal dynamic config
│   └── huly/setup.sh           # Huly self-host setup with port remapping
├── backend/
│   ├── pyproject.toml          # uv-managed, Python 3.12
│   ├── forge/
│   │   ├── api/                # FastAPI routers and Pydantic schemas
│   │   ├── agents/             # LangGraph workflows (blueprint, execution, validation, workorder_generator, openhands_integration, llm)
│   │   ├── audit/              # Audit layer
│   │   ├── benchmark/          # M8 comparator (runner, metrics, persistence, report, tasks)
│   │   ├── collab/             # Yjs collaboration server
│   │   ├── config.py           # Settings and model routing
│   │   ├── db.py               # SQLAlchemy session factory
│   │   ├── db_migrations.py    # Idempotent schema migrations
│   │   ├── extraction/         # LlamaIndex feature extraction
│   │   ├── huly/               # One-way mirror sync to Huly
│   │   ├── indexing/           # tree-sitter codebase indexer
│   │   ├── models/             # SQLAlchemy models
│   │   ├── observability/      # OpenTelemetry and middleware
│   │   ├── security/           # Gitleaks pre-flight, Bandit SAST
│   │   └── temporal/           # Temporal workflows and activities
│   └── tests/                  # 19 backend test modules
├── frontend/
│   ├── package.json            # Next.js 16, React 19, Tailwind 4, TanStack Query, Yjs
│   └── src/
│       ├── app/                # Next.js App Router pages (requirements, blueprints, work-orders, agents, validation, audit, settings, tasks)
│       ├── components/         # React components
│       │   └── __tests__/      # 31 Vitest spec files
│       └── lib/                # API client and utilities
└── benchmark/
    ├── fixtures/               # Benchmark fixtures
    ├── results/                # Generated benchmark reports
    └── tasks/                  # Three fixed task definitions and pre-baked diffs
```

## License

Forge is released under the MIT License.

Bundled or referenced dependencies carry their own licenses:

- PostgreSQL: PostgreSQL License (a permissive license similar to BSD).
- Temporal: MIT (server) and MIT (Python SDK).
- Huly: EPL-2.0.
- LangGraph, LangChain, LiteLLM, LlamaIndex, OpenHands SDK, Gitleaks, Bandit, Playwright, Yjs, y-websocket, Next.js, Tailwind CSS, TanStack Query: MIT or Apache 2.0 (see each package for details).
- pgvector: PostgreSQL License.

This README covers Forge itself. Verify upstream licenses before redistribution.
