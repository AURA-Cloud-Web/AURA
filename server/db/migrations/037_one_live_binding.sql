-- A person holds each role once. Without this, a role that was given twice still worked
-- after it was taken away once.
SET LOCAL lock_timeout = '10s';

-- Of several live copies, keep the one that lasts longest.
UPDATE role_bindings b
SET revoked = TRUE
WHERE NOT b.revoked
  AND EXISTS (
      SELECT 1 FROM role_bindings other
      WHERE other.erp_id = b.erp_id AND other.binding = b.binding AND NOT other.revoked
        AND (COALESCE(other.expires_at, 'infinity'), other.id) > (COALESCE(b.expires_at, 'infinity'), b.id)
  );

CREATE UNIQUE INDEX IF NOT EXISTS role_bindings_one_live
    ON role_bindings (erp_id, binding) WHERE NOT revoked;
