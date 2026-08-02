UPDATE webhook_credentials
SET status = 'revoked',
    hash_algorithm = 'pbkdf2-hmac-sha256',
    hash_iterations = 600000,
    salt = decode(md5(id::text || ':revoked-webhook-salt'), 'hex'),
    secret_hash = decode(
        md5(id::text || ':revoked-webhook-hash-1')
        || md5(id::text || ':revoked-webhook-hash-2'),
        'hex'
    ),
    updated_at = now()
WHERE hash_algorithm <> 'pbkdf2-hmac-sha256'
   OR hash_iterations NOT BETWEEN 600000 AND 1200000
   OR octet_length(salt) NOT BETWEEN 16 AND 64
   OR octet_length(secret_hash) <> 32;

ALTER TABLE webhook_credentials
    DROP CONSTRAINT IF EXISTS webhook_credentials_hash_algorithm_check,
    DROP CONSTRAINT IF EXISTS webhook_credentials_hash_iterations_check,
    DROP CONSTRAINT IF EXISTS webhook_credentials_salt_length_check,
    DROP CONSTRAINT IF EXISTS webhook_credentials_secret_hash_length_check;

ALTER TABLE webhook_credentials
    ADD CONSTRAINT webhook_credentials_hash_algorithm_check
        CHECK (hash_algorithm = 'pbkdf2-hmac-sha256'),
    ADD CONSTRAINT webhook_credentials_hash_iterations_check
        CHECK (hash_iterations BETWEEN 600000 AND 1200000),
    ADD CONSTRAINT webhook_credentials_salt_length_check
        CHECK (octet_length(salt) BETWEEN 16 AND 64),
    ADD CONSTRAINT webhook_credentials_secret_hash_length_check
        CHECK (octet_length(secret_hash) = 32);

CREATE INDEX IF NOT EXISTS incidents_organization_fingerprint_starts_at_idx
    ON incidents (organization_id, fingerprint, (payload ->> 'starts_at'), created_at DESC);
