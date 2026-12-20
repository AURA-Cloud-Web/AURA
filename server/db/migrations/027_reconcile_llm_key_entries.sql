-- Bring user_llm_key_entries back in line with user_llm_keys.
--
-- Migration 026 copied every saved key into user_llm_key_entries once, but the API
-- never used that table: its feature check looked for a connection-module attribute
-- that does not exist. Keys saved, replaced or removed since then changed only
-- user_llm_keys. The API now reads user_llm_key_entries, so without this step a
-- replaced key would revert to the old one and a removed key would come back.

-- Keys removed since the backfill. Paused entries are kept: pausing every key also
-- clears the user_llm_keys row, and that is not a removal.
DELETE FROM user_llm_key_entries e
WHERE e.id = 'legacy-' || e.erp_id || '-' || e.provider
  AND e.is_active
  AND NOT EXISTS (
      SELECT 1 FROM user_llm_keys k
      WHERE k.erp_id = e.erp_id AND k.provider = e.provider
  );

-- Keys saved for the first time, or replaced, since the backfill.
INSERT INTO user_llm_key_entries (
    id, erp_id, provider, label, key_cipher, key_hint, is_active, priority, created_at, updated_at
)
SELECT
    'legacy-' || k.erp_id || '-' || k.provider,
    k.erp_id,
    k.provider,
    'Primary key',
    k.key_cipher,
    k.key_hint,
    TRUE,
    0,
    k.updated_at,
    k.updated_at
FROM user_llm_keys k
WHERE NOT EXISTS (
    SELECT 1 FROM user_llm_key_entries e
    WHERE e.erp_id = k.erp_id AND e.provider = k.provider AND e.key_cipher = k.key_cipher
)
ON CONFLICT (id) DO UPDATE
SET key_cipher = EXCLUDED.key_cipher,
    key_hint   = EXCLUDED.key_hint,
    is_active  = TRUE,
    last_error = NULL,
    updated_at = EXCLUDED.updated_at;
