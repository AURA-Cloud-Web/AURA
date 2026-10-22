-- Per-user "bring your own key" credentials for hosted LLM providers (Settings page).
--
-- key_cipher holds a Fernet token (see pipeline/user_llm_keys.py); the plaintext key
-- is never stored. key_hint is the last four characters only, so the UI can show
-- "...a1b2" without ever decrypting. One row per (user, provider), so saving again
-- replaces the previous key.
--
-- erp_id deliberately has no foreign key to user_identity_map, matching
-- role_bindings: a save must not fail because an identity row is missing.

CREATE TABLE IF NOT EXISTS user_llm_keys (
    erp_id      TEXT NOT NULL,
    provider    TEXT NOT NULL CHECK (provider IN ('gemini', 'groq')),
    key_cipher  TEXT NOT NULL,
    key_hint    TEXT NOT NULL CHECK (char_length(key_hint) <= 8),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (erp_id, provider)
);

GRANT SELECT, INSERT, UPDATE, DELETE ON user_llm_keys TO aura_app;
