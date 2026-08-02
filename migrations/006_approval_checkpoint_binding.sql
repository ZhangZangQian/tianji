ALTER TABLE approvals
    ADD COLUMN IF NOT EXISTS organization_id uuid,
    ADD COLUMN IF NOT EXISTS expires_at timestamptz,
    ADD COLUMN IF NOT EXISTS checkpoint_thread_id text,
    ADD COLUMN IF NOT EXISTS checkpoint_namespace text,
    ADD COLUMN IF NOT EXISTS interrupt_id text,
    ADD COLUMN IF NOT EXISTS resumed_at timestamptz;

UPDATE approvals AS approval
SET organization_id = conversation.organization_id
FROM agent_runs AS run
JOIN conversations AS conversation ON conversation.id = run.conversation_id
WHERE approval.run_id = run.id
  AND approval.organization_id IS NULL;

UPDATE approvals
SET status = 'expired',
    expires_at = created_at,
    checkpoint_thread_id = run_id::text,
    checkpoint_namespace = 'legacy',
    interrupt_id = id::text
WHERE expires_at IS NULL
   OR checkpoint_thread_id IS NULL
   OR checkpoint_namespace IS NULL
   OR interrupt_id IS NULL;

ALTER TABLE approvals
    ALTER COLUMN organization_id SET NOT NULL,
    ALTER COLUMN expires_at SET NOT NULL,
    ALTER COLUMN checkpoint_thread_id SET NOT NULL,
    ALTER COLUMN checkpoint_namespace SET NOT NULL,
    ALTER COLUMN checkpoint_namespace SET DEFAULT '',
    ALTER COLUMN interrupt_id SET NOT NULL;

ALTER TABLE approvals
    DROP CONSTRAINT IF EXISTS approvals_status_check,
    DROP CONSTRAINT IF EXISTS approvals_organization_fkey;

ALTER TABLE approvals
    ADD CONSTRAINT approvals_status_check
        CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
    ADD CONSTRAINT approvals_organization_fkey
        FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE RESTRICT;

DROP INDEX IF EXISTS approvals_checkpoint_interrupt_idx;
CREATE UNIQUE INDEX approvals_checkpoint_interrupt_idx
    ON approvals (checkpoint_thread_id, checkpoint_namespace, interrupt_id)
    WHERE status = 'pending';
