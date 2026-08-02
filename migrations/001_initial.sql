CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION reject_append_only_change()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END;
$$;

CREATE TABLE IF NOT EXISTS organizations (
    id uuid PRIMARY KEY,
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS environments (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    name text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name),
    CONSTRAINT environments_organization_id_id_key UNIQUE (organization_id, id)
);

CREATE TABLE IF NOT EXISTS clusters (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    environment_id uuid REFERENCES environments(id) ON DELETE RESTRICT,
    external_id text NOT NULL,
    name text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, external_id),
    CONSTRAINT clusters_organization_id_id_key UNIQUE (organization_id, id),
    CONSTRAINT clusters_organization_environment_fkey
        FOREIGN KEY (organization_id, environment_id)
        REFERENCES environments (organization_id, id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS conversations (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    status text NOT NULL CHECK (status IN ('active', 'idle', 'archived')),
    title text,
    context jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT conversations_organization_id_id_key UNIQUE (organization_id, id)
);

CREATE TABLE IF NOT EXISTS agent_runs (
    id uuid PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE RESTRICT,
    status text NOT NULL CHECK (
        status IN ('queued', 'running', 'waiting', 'finished', 'failed', 'cancelled')
    ),
    outcome text CHECK (
        outcome IS NULL OR outcome IN ('responded', 'completed', 'waiting', 'failed', 'cancelled')
    ),
    input_text text NOT NULL,
    snapshot jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS operations (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL UNIQUE REFERENCES agent_runs(id) ON DELETE RESTRICT,
    tool_name text NOT NULL,
    status text NOT NULL CHECK (
        status IN ('open', 'investigating', 'waiting_approval', 'executing', 'verifying', 'closed')
    ),
    outcome text CHECK (
        outcome IS NULL OR outcome IN ('investigated', 'executed', 'verified', 'escalated', 'inconclusive')
    ),
    evidence_references jsonb NOT NULL DEFAULT '[]'::jsonb,
    snapshot jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS incidents (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    conversation_id uuid REFERENCES conversations(id) ON DELETE RESTRICT,
    fingerprint text NOT NULL,
    status text NOT NULL DEFAULT 'active',
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, fingerprint),
    CONSTRAINT incidents_organization_conversation_fkey
        FOREIGN KEY (organization_id, conversation_id)
        REFERENCES conversations (organization_id, id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS approval_resume_generations (
    id uuid PRIMARY KEY,
    generation_order bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    run_id uuid NOT NULL REFERENCES agent_runs(id) ON DELETE RESTRICT,
    operation_id uuid REFERENCES operations(id) ON DELETE RESTRICT,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    checkpoint_thread_id text NOT NULL,
    checkpoint_namespace text NOT NULL DEFAULT '{"path":[],"version":1}',
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'claimed', 'completed', 'ambiguous', 'expired')),
    resume_execution_key text NOT NULL UNIQUE,
    claim_owner text,
    claimed_at timestamptz,
    completed_at timestamptz,
    ambiguous_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS approval_resume_generations_pending_idx
    ON approval_resume_generations (checkpoint_thread_id, checkpoint_namespace)
    WHERE status = 'pending';

CREATE TABLE IF NOT EXISTS approvals (
    id uuid PRIMARY KEY,
    generation_id uuid NOT NULL,
    run_id uuid NOT NULL REFERENCES agent_runs(id) ON DELETE RESTRICT,
    operation_id uuid REFERENCES operations(id) ON DELETE RESTRICT,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    request_hash text NOT NULL,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
    request_payload jsonb NOT NULL,
    decision_payload jsonb,
    expires_at timestamptz NOT NULL,
    checkpoint_thread_id text NOT NULL,
    checkpoint_namespace text NOT NULL DEFAULT '{"path":[],"version":1}',
    interrupt_id text NOT NULL,
    target_scope jsonb NOT NULL,
    execution_key text NOT NULL UNIQUE,
    execution_claimed_at timestamptz,
    resumed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT approvals_generation_fkey
        FOREIGN KEY (generation_id)
        REFERENCES approval_resume_generations(id) ON DELETE RESTRICT,
    CONSTRAINT approvals_organization_fkey
        FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS installed_skills (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    name text NOT NULL,
    version text NOT NULL,
    digest text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    content_root text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, name, digest),
    CONSTRAINT installed_skills_organization_id_id_key UNIQUE (organization_id, id)
);

CREATE TABLE IF NOT EXISTS skill_assignments (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    installed_skill_id uuid NOT NULL REFERENCES installed_skills(id) ON DELETE RESTRICT,
    agent_profile text NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, installed_skill_id, agent_profile),
    CONSTRAINT skill_assignments_organization_skill_fkey
        FOREIGN KEY (organization_id, installed_skill_id)
        REFERENCES installed_skills (organization_id, id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS application_events (
    id uuid PRIMARY KEY,
    position bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    aggregate_type text NOT NULL,
    aggregate_id uuid NOT NULL,
    event_type text NOT NULL,
    payload_version integer NOT NULL CHECK (payload_version > 0),
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS application_events_aggregate_position_idx
    ON application_events (aggregate_id, position);

CREATE TABLE IF NOT EXISTS tool_call_records (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    cluster_id uuid NOT NULL REFERENCES clusters(id) ON DELETE RESTRICT,
    run_id uuid REFERENCES agent_runs(id) ON DELETE RESTRICT,
    call_id text NOT NULL,
    tool_name text NOT NULL,
    idempotency_key text,
    request_fingerprint text NOT NULL,
    payload jsonb NOT NULL,
    result_payload jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (organization_id, cluster_id, idempotency_key),
    CONSTRAINT tool_call_records_organization_cluster_fkey
        FOREIGN KEY (organization_id, cluster_id)
        REFERENCES clusters (organization_id, id) ON DELETE RESTRICT
);

DO $$
DECLARE
    table_name text;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'organizations',
        'environments',
        'clusters',
        'conversations',
        'agent_runs',
        'operations',
        'incidents',
        'approval_resume_generations',
        'approvals',
        'installed_skills',
        'skill_assignments',
        'tool_call_records'
    ]
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS %I_set_updated_at ON %I', table_name, table_name);
        EXECUTE format(
            'CREATE TRIGGER %I_set_updated_at BEFORE UPDATE ON %I '
            'FOR EACH ROW EXECUTE FUNCTION set_updated_at()',
            table_name,
            table_name
        );
    END LOOP;
END;
$$;

DROP TRIGGER IF EXISTS application_events_append_only ON application_events;
CREATE TRIGGER application_events_append_only
BEFORE UPDATE OR DELETE ON application_events
FOR EACH ROW EXECUTE FUNCTION reject_append_only_change();
