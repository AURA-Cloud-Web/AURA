-- One row per Idempotency-Key that a client sent with a request that creates
-- something, so a repeated request gets the first answer instead of a second
-- record. Rows are removed after a day. See api/middleware/idempotency.py.
CREATE TABLE IF NOT EXISTS idempotency_keys (
    erp_id       TEXT NOT NULL,
    key          TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code  SMALLINT,              -- NULL while the first request runs
    response     JSONB,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (erp_id, key)
);

CREATE INDEX IF NOT EXISTS idx_idempotency_keys_created_at ON idempotency_keys (created_at);

GRANT SELECT, INSERT, UPDATE, DELETE ON idempotency_keys TO aura_app;

-- Stored answers are private to their owner, so hosted API roles get nothing.
REVOKE ALL ON idempotency_keys FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON idempotency_keys FROM anon;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON idempotency_keys FROM authenticated;
    END IF;
END $$;
