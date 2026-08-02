CREATE TABLE IF NOT EXISTS evidence (
    id uuid PRIMARY KEY,
    uri text NOT NULL UNIQUE,
    source text NOT NULL CHECK (source IN ('kubernetes', 'prometheus', 'loki', 'change')),
    captured_at timestamptz NOT NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    redaction_version text NOT NULL,
    locator text NOT NULL,
    query jsonb NOT NULL,
    excerpt text NOT NULL,
    truncated boolean NOT NULL,
    encrypted_raw bytea,
    encryption_key_id text,
    encryption_nonce bytea,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (
        (encrypted_raw IS NULL AND encryption_key_id IS NULL AND encryption_nonce IS NULL)
        OR
        (encrypted_raw IS NOT NULL AND encryption_key_id IS NOT NULL AND encryption_nonce IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS audit_events (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
    event_type text NOT NULL,
    payload_version integer NOT NULL CHECK (payload_version > 0),
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS audit_events_organization_created_idx
    ON audit_events (organization_id, created_at, id);

DROP TRIGGER IF EXISTS evidence_set_updated_at ON evidence;
CREATE TRIGGER evidence_set_updated_at
BEFORE UPDATE ON evidence
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS audit_events_append_only ON audit_events;
CREATE TRIGGER audit_events_append_only
BEFORE UPDATE OR DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION reject_append_only_change();

DROP TRIGGER IF EXISTS audit_events_append_only_truncate ON audit_events;
CREATE TRIGGER audit_events_append_only_truncate
BEFORE TRUNCATE ON audit_events
FOR EACH STATEMENT EXECUTE FUNCTION reject_append_only_change();
