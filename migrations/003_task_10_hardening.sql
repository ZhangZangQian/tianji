DROP TRIGGER IF EXISTS audit_events_append_only_truncate ON audit_events;
CREATE TRIGGER audit_events_append_only_truncate
BEFORE TRUNCATE ON audit_events
FOR EACH STATEMENT EXECUTE FUNCTION reject_append_only_change();

ALTER TABLE tool_call_records
    ADD COLUMN IF NOT EXISTS cluster_id uuid;

ALTER TABLE tool_call_records
    DROP CONSTRAINT IF EXISTS tool_call_records_organization_id_idempotency_key_key;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM tool_call_records WHERE cluster_id IS NULL) THEN
        RAISE EXCEPTION
            'tool_call_records.cluster_id requires an explicit legacy-data backfill';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM clusters c
        JOIN environments e ON e.id = c.environment_id
        WHERE c.organization_id <> e.organization_id
    ) THEN
        RAISE EXCEPTION 'clusters contain cross-organization environment links';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM incidents i
        JOIN conversations c ON c.id = i.conversation_id
        WHERE i.organization_id <> c.organization_id
    ) THEN
        RAISE EXCEPTION 'incidents contain cross-organization conversation links';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM skill_assignments a
        JOIN installed_skills s ON s.id = a.installed_skill_id
        WHERE a.organization_id <> s.organization_id
    ) THEN
        RAISE EXCEPTION 'skill assignments contain cross-organization skill links';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM tool_call_records t
        JOIN clusters c ON c.id = t.cluster_id
        WHERE t.organization_id <> c.organization_id
    ) THEN
        RAISE EXCEPTION 'tool calls contain cross-organization cluster links';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'tool_call_records_cluster_id_fkey'
          AND conrelid = 'tool_call_records'::regclass
    ) THEN
        ALTER TABLE tool_call_records
            ADD CONSTRAINT tool_call_records_cluster_id_fkey
            FOREIGN KEY (cluster_id) REFERENCES clusters(id) ON DELETE RESTRICT;
    END IF;
END $$;

ALTER TABLE tool_call_records
    DROP CONSTRAINT IF EXISTS tool_call_records_cluster_required;
ALTER TABLE tool_call_records
    ALTER COLUMN cluster_id SET NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS tool_call_records_org_cluster_idempotency_key_idx
    ON tool_call_records (organization_id, cluster_id, idempotency_key);

CREATE UNIQUE INDEX IF NOT EXISTS environments_organization_id_id_key
    ON environments (organization_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS clusters_organization_id_id_key
    ON clusters (organization_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS conversations_organization_id_id_key
    ON conversations (organization_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS installed_skills_organization_id_id_key
    ON installed_skills (organization_id, id);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'clusters_organization_environment_fkey'
          AND conrelid = 'clusters'::regclass
    ) THEN
        ALTER TABLE clusters
            ADD CONSTRAINT clusters_organization_environment_fkey
            FOREIGN KEY (organization_id, environment_id)
            REFERENCES environments (organization_id, id)
            ON DELETE RESTRICT;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'incidents_organization_conversation_fkey'
          AND conrelid = 'incidents'::regclass
    ) THEN
        ALTER TABLE incidents
            ADD CONSTRAINT incidents_organization_conversation_fkey
            FOREIGN KEY (organization_id, conversation_id)
            REFERENCES conversations (organization_id, id)
            ON DELETE RESTRICT;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'skill_assignments_organization_skill_fkey'
          AND conrelid = 'skill_assignments'::regclass
    ) THEN
        ALTER TABLE skill_assignments
            ADD CONSTRAINT skill_assignments_organization_skill_fkey
            FOREIGN KEY (organization_id, installed_skill_id)
            REFERENCES installed_skills (organization_id, id)
            ON DELETE RESTRICT;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'tool_call_records_organization_cluster_fkey'
          AND conrelid = 'tool_call_records'::regclass
    ) THEN
        ALTER TABLE tool_call_records
            ADD CONSTRAINT tool_call_records_organization_cluster_fkey
            FOREIGN KEY (organization_id, cluster_id)
            REFERENCES clusters (organization_id, id)
            ON DELETE RESTRICT;
    END IF;
END $$;

ALTER TABLE tool_call_records VALIDATE CONSTRAINT tool_call_records_cluster_id_fkey;
ALTER TABLE clusters VALIDATE CONSTRAINT clusters_organization_environment_fkey;
ALTER TABLE incidents VALIDATE CONSTRAINT incidents_organization_conversation_fkey;
ALTER TABLE skill_assignments VALIDATE CONSTRAINT skill_assignments_organization_skill_fkey;
ALTER TABLE tool_call_records
    VALIDATE CONSTRAINT tool_call_records_organization_cluster_fkey;
