-- Forge Knowledge Graph — Postgres initialization
-- Runs once on first container start (mounted into /docker-entrypoint-initdb.d).
-- Creates the pgvector extension, the full knowledge-graph schema, the
-- append-only audit log, the codebase-index table, and the Huly fallback
-- task-tracking table. Also provisions a least-privilege application role.

-- ---------------------------------------------------------------------------
-- Extensions
-- ---------------------------------------------------------------------------
CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------------------
-- Core entities (knowledge graph nodes)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS requirements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT NOT NULL,
    content TEXT NOT NULL,          -- markdown PRD
    structured_fields JSONB,        -- goals, non_goals, success_metrics, constraints
    version INT NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'draft',  -- draft, approved, archived
    author TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT requirements_status_check
        CHECK (status IN ('draft', 'approved', 'archived'))
);

CREATE TABLE IF NOT EXISTS feature_nodes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    parent_id UUID REFERENCES feature_nodes(id),
    requirement_id UUID NOT NULL REFERENCES requirements(id),
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    architectural_notes TEXT,
    dependencies UUID[],           -- array of feature_node IDs
    status TEXT NOT NULL DEFAULT 'proposed',  -- proposed, approved, in_progress, done, rejected
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    approved_by TEXT,
    approved_at TIMESTAMPTZ,
    CONSTRAINT feature_nodes_status_check
        CHECK (status IN ('proposed', 'approved', 'in_progress', 'done', 'rejected'))
);

CREATE TABLE IF NOT EXISTS work_orders (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    feature_node_id UUID NOT NULL REFERENCES feature_nodes(id),
    title TEXT NOT NULL,
    implementation_plan TEXT NOT NULL,
    acceptance_criteria TEXT[],
    files_to_touch TEXT[],         -- identified by codebase indexing
    status TEXT NOT NULL DEFAULT 'pending',  -- pending, approved, assigned, in_progress, review, done, failed
    assigned_agent_run_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT work_orders_status_check
        CHECK (status IN ('pending', 'approved', 'assigned', 'in_progress', 'review', 'done', 'failed'))
);

CREATE TABLE IF NOT EXISTS agent_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    work_order_id UUID NOT NULL REFERENCES work_orders(id),
    orchestrator_model TEXT NOT NULL,
    worker_model TEXT NOT NULL,
    reviewer_model TEXT NOT NULL,
    diff TEXT,
    status TEXT NOT NULL DEFAULT 'pending',  -- pending, running, success, failed, blocked
    cost DECIMAL(10,4),
    duration_seconds INT,
    temporal_workflow_id TEXT,
    gitleaks_status TEXT,          -- pass, fail, not_run
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    -- M6 governance: commit hash for reverse trace (VAL-GOV-003, VAL-CROSS-023)
    commit_hash TEXT,              -- git commit hash when the diff is merged
    merged_at TIMESTAMPTZ,         -- when the merge event occurred
    merged_by TEXT,                -- actor who merged (human email or "system")
    CONSTRAINT agent_runs_status_check
        CHECK (status IN ('pending', 'running', 'success', 'failed', 'blocked'))
);

-- Index for reverse trace by commit hash (VAL-GOV-003, VAL-CROSS-023)
CREATE INDEX IF NOT EXISTS agent_runs_commit_hash_idx
    ON agent_runs (commit_hash) WHERE commit_hash IS NOT NULL;

CREATE TABLE IF NOT EXISTS validation_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_run_id UUID NOT NULL REFERENCES agent_runs(id),
    test_results JSONB,            -- unit/integration test output
    sast_results JSONB,            -- Bandit + ESLint security findings
    qa_findings JSONB,             -- Playwright QA results
    status TEXT NOT NULL,          -- pass, fail
    follow_up_work_order_id UUID REFERENCES work_orders(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT validation_results_status_check
        CHECK (status IN ('pass', 'fail'))
);

-- Link agent_runs.assigned back to work_orders after both tables exist.
ALTER TABLE work_orders
    DROP CONSTRAINT IF EXISTS work_orders_assigned_agent_run_id_fkey;
ALTER TABLE work_orders
    ADD CONSTRAINT work_orders_assigned_agent_run_id_fkey
    FOREIGN KEY (assigned_agent_run_id) REFERENCES agent_runs(id);

-- ---------------------------------------------------------------------------
-- Audit log (append-only, immutable)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_events (
    id BIGSERIAL PRIMARY KEY,
    entity_type TEXT NOT NULL,     -- requirement, feature_node, work_order, agent_run, validation_result
    entity_id UUID NOT NULL,
    action TEXT NOT NULL,          -- created, updated, approved, rejected, executed, validated, merged, archived
    actor TEXT NOT NULL,           -- user email or "system" or "agent:<model>"
    metadata JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS audit_events_entity_idx
    ON audit_events (entity_type, entity_id);

-- M6 governance: GIN index for querying audit_events.metadata JSONB by
-- commit_hash (VAL-GOV-006, VAL-CROSS-023). Allows fast lookup of audit
-- events whose metadata contains a specific commit_hash key/value.
CREATE INDEX IF NOT EXISTS audit_events_metadata_gin_idx
    ON audit_events USING gin (metadata jsonb_path_ops);

-- ---------------------------------------------------------------------------
-- M6 Governance: Approval gates (VAL-GOV-007)
-- Configurable human sign-off requirement before Work Orders execute
-- against protected branches (e.g. main). Single-row-per-branch config.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS approval_gates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch TEXT NOT NULL UNIQUE,             -- e.g. "main", "release/*"
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    require_sign_off BOOLEAN NOT NULL DEFAULT TRUE,
    -- Who last approved/modified the gate config (for audit)
    updated_by TEXT NOT NULL DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Seed a default gate for "main" (VAL-GOV-007)
INSERT INTO approval_gates (branch, enabled, require_sign_off, updated_by)
VALUES ('main', true, true, 'system')
ON CONFLICT (branch) DO NOTHING;

-- ---------------------------------------------------------------------------
-- Codebase indexing (pgvector)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS code_chunks (
    id BIGSERIAL PRIMARY KEY,
    repo_path TEXT NOT NULL,
    file_path TEXT NOT NULL,
    language TEXT,
    symbol_type TEXT,              -- function, class, method, module, doc_chunk
    symbol_name TEXT,
    start_line INT,
    end_line INT,
    content TEXT NOT NULL,
    embedding vector(768),         -- nomic-embed-text dimension
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS code_chunks_embedding_hnsw_idx
    ON code_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS code_chunks_file_path_idx ON code_chunks (file_path);
CREATE INDEX IF NOT EXISTS code_chunks_symbol_type_idx ON code_chunks (symbol_type);
CREATE INDEX IF NOT EXISTS code_chunks_repo_path_idx ON code_chunks (repo_path);
-- Idempotency: a unique chunk is identified by its location within a repo.
-- Re-indexing the same file upserts on this key so duplicates never
-- accumulate (VAL-WORKORDER-010).
CREATE UNIQUE INDEX IF NOT EXISTS code_chunks_idempotency_idx
    ON code_chunks (repo_path, file_path, symbol_name, start_line);

-- ---------------------------------------------------------------------------
-- Huly fallback: lightweight task tracking
-- Used when the RAM budget cannot accommodate the full Huly stack. Forge
-- Postgres remains the canonical source of truth; this table backs a
-- Next.js TaskBoard component in place of the Huly UI.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS task_tracking (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_type TEXT NOT NULL,     -- feature_node, work_order
    entity_id UUID NOT NULL,
    title TEXT NOT NULL,
    huly_equivalent_field TEXT,    -- epic | task (what this maps to in Huly)
    huly_id TEXT,                  -- Huly-side ID (epic/task) when Huly is enabled
    parent_huly_id TEXT,           -- Huly epic ID this task is linked to (work orders only)
    status TEXT NOT NULL DEFAULT 'todo',  -- todo, in_progress, review, done
    assignee TEXT,
    comments JSONB DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT task_tracking_entity_type_check
        CHECK (entity_type IN ('feature_node', 'work_order')),
    CONSTRAINT task_tracking_status_check
        CHECK (status IN ('todo', 'in_progress', 'review', 'done'))
);

CREATE INDEX IF NOT EXISTS task_tracking_entity_idx
    ON task_tracking (entity_type, entity_id);
CREATE INDEX IF NOT EXISTS task_tracking_status_idx ON task_tracking (status);

-- ---------------------------------------------------------------------------
-- Least-privilege application role
-- The FastAPI backend connects as forge_app (NOT the superuser). audit_events
-- is append-only for this role: SELECT/INSERT are granted, UPDATE/DELETE are
-- explicitly revoked, enforcing NFR3 immutability at the database level.
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'forge_app') THEN
        CREATE ROLE forge_app LOGIN PASSWORD 'forge_app' NOSUPERUSER;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO forge_app;

-- Full CRUD on mutable tables.
GRANT SELECT, INSERT, UPDATE, DELETE ON
    requirements,
    feature_nodes,
    work_orders,
    agent_runs,
    validation_results,
    code_chunks,
    task_tracking,
    approval_gates
TO forge_app;

-- Append-only on the audit log: no UPDATE, no DELETE.
GRANT SELECT, INSERT ON audit_events TO forge_app;
REVOKE UPDATE, DELETE ON audit_events FROM forge_app;

-- Sequence access (BIGSERIAL columns).
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO forge_app;

-- Ensure future tables created by the superuser follow the same defaults.
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO forge_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO forge_app;
