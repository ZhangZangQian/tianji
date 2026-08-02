CREATE TABLE IF NOT EXISTS approval_resume_generations (
    id uuid PRIMARY KEY,
    generation_order bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    run_id uuid NOT NULL REFERENCES agent_runs(id) ON DELETE RESTRICT,
    operation_id uuid REFERENCES operations(id) ON DELETE RESTRICT,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    checkpoint_thread_id text NOT NULL,
    checkpoint_namespace text NOT NULL DEFAULT '{"path":[],"version":1}',
    status text NOT NULL DEFAULT 'pending',
    resume_execution_key text NOT NULL UNIQUE,
    claim_owner text,
    claimed_at timestamptz,
    completed_at timestamptz,
    ambiguous_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE approvals
    ADD COLUMN IF NOT EXISTS generation_id uuid,
    ADD COLUMN IF NOT EXISTS target_scope jsonb,
    ADD COLUMN IF NOT EXISTS execution_key text,
    ADD COLUMN IF NOT EXISTS execution_claimed_at timestamptz;

DO $$
DECLARE
    approval_row approvals%ROWTYPE;
    generation_status text;
BEGIN
    -- Pre-generation approvals did not persist enough target authorization or
    -- execution-claim state to resume safely. Invalidate them fail-closed.
    UPDATE approvals
    SET status = 'expired',
        expires_at = LEAST(expires_at, now()),
        updated_at = now()
    WHERE generation_id IS NULL
      AND status = 'pending';

    FOR approval_row IN
        SELECT * FROM approvals WHERE generation_id IS NULL ORDER BY created_at, id
    LOOP
        generation_status := CASE
            WHEN approval_row.status = 'expired' THEN 'expired'
            WHEN approval_row.resumed_at IS NOT NULL THEN 'completed'
            WHEN approval_row.status IN ('approved', 'rejected') THEN 'ambiguous'
            ELSE 'pending'
        END;

        INSERT INTO approval_resume_generations (
            id,
            run_id,
            operation_id,
            organization_id,
            checkpoint_thread_id,
            checkpoint_namespace,
            status,
            resume_execution_key,
            claim_owner,
            claimed_at,
            completed_at,
            ambiguous_at,
            created_at,
            updated_at
        )
        VALUES (
            approval_row.id,
            approval_row.run_id,
            approval_row.operation_id,
            approval_row.organization_id,
            approval_row.checkpoint_thread_id,
            CASE
                WHEN approval_row.checkpoint_namespace = ''
                    THEN '{"path":[],"version":1}'
                ELSE jsonb_build_object(
                    'path', jsonb_build_array(approval_row.checkpoint_namespace),
                    'version', 1
                )::text
            END,
            generation_status,
            'approval-resume-' || approval_row.id::text,
            CASE WHEN generation_status IN ('completed', 'ambiguous') THEN 'legacy' END,
            CASE WHEN generation_status IN ('completed', 'ambiguous') THEN approval_row.updated_at END,
            approval_row.resumed_at,
            CASE WHEN generation_status = 'ambiguous' THEN approval_row.updated_at END,
            approval_row.created_at,
            approval_row.updated_at
        )
        ON CONFLICT (id) DO NOTHING;

        UPDATE approvals
        SET generation_id = approval_row.id,
            checkpoint_namespace = CASE
                WHEN approval_row.checkpoint_namespace = ''
                    THEN '{"path":[],"version":1}'
                ELSE jsonb_build_object(
                    'path', jsonb_build_array(approval_row.checkpoint_namespace),
                    'version', 1
                )::text
            END,
            target_scope = jsonb_build_object(
                'organization_id', approval_row.organization_id::text,
                'environment', NULL,
                'cluster', NULL,
                'namespaces', '[]'::jsonb
            ),
            execution_key = 'approval-execution-' || approval_row.id::text
        WHERE id = approval_row.id;
    END LOOP;
END $$;

ALTER TABLE approvals
    ALTER COLUMN generation_id SET NOT NULL,
    ALTER COLUMN target_scope SET NOT NULL,
    ALTER COLUMN execution_key SET NOT NULL,
    ALTER COLUMN checkpoint_namespace SET DEFAULT '{"path":[],"version":1}';

ALTER TABLE approvals
    DROP CONSTRAINT IF EXISTS approvals_generation_fkey;

ALTER TABLE approvals
    ADD CONSTRAINT approvals_generation_fkey
        FOREIGN KEY (generation_id)
        REFERENCES approval_resume_generations(id)
        ON DELETE RESTRICT;

ALTER TABLE approval_resume_generations
    DROP CONSTRAINT IF EXISTS approval_resume_generations_status_check;

ALTER TABLE approval_resume_generations
    ADD CONSTRAINT approval_resume_generations_status_check
        CHECK (status IN ('pending', 'claimed', 'completed', 'ambiguous', 'expired'));

DROP INDEX IF EXISTS approvals_checkpoint_interrupt_idx;
CREATE UNIQUE INDEX IF NOT EXISTS approvals_generation_interrupt_idx
    ON approvals (generation_id, interrupt_id);

CREATE UNIQUE INDEX IF NOT EXISTS approvals_execution_key_idx
    ON approvals (execution_key);

CREATE UNIQUE INDEX IF NOT EXISTS approval_resume_generations_pending_idx
    ON approval_resume_generations (checkpoint_thread_id, checkpoint_namespace)
    WHERE status = 'pending';
