CREATE TABLE IF NOT EXISTS webhook_credentials (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    token_id text NOT NULL UNIQUE,
    hash_algorithm text NOT NULL,
    hash_iterations integer NOT NULL CHECK (hash_iterations > 0),
    salt bytea NOT NULL,
    secret_hash bytea NOT NULL,
    status text NOT NULL CHECK (status IN ('active', 'revoked')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT webhook_credentials_organization_fkey
        FOREIGN KEY (organization_id) REFERENCES organizations(id) ON DELETE RESTRICT
);

ALTER TABLE incidents
    DROP CONSTRAINT IF EXISTS incidents_organization_id_fingerprint_key;

CREATE UNIQUE INDEX IF NOT EXISTS incidents_active_organization_fingerprint_idx
    ON incidents (organization_id, fingerprint)
    WHERE status = 'active';

CREATE INDEX IF NOT EXISTS incidents_organization_fingerprint_created_idx
    ON incidents (organization_id, fingerprint, created_at DESC);

DROP TRIGGER IF EXISTS webhook_credentials_set_updated_at ON webhook_credentials;
CREATE TRIGGER webhook_credentials_set_updated_at
BEFORE UPDATE ON webhook_credentials
FOR EACH ROW EXECUTE FUNCTION set_updated_at();
