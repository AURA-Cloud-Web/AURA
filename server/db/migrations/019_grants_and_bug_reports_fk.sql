-- Wave 1 (P0): Grant missing table/sequence permissions to aura_app and allow
-- guest bug reports without violating user_identity_map foreign key.

GRANT SELECT, INSERT ON latency_logs TO aura_app;
GRANT USAGE, SELECT ON SEQUENCE latency_logs_id_seq TO aura_app;
GRANT USAGE, SELECT ON SEQUENCE notification_log_id_seq TO aura_app;

-- Guests submit bug reports with a synthetic GUEST-* erp_id that does not
-- exist in user_identity_map; drop the FK constraint so guest reports succeed.
ALTER TABLE bug_reports DROP CONSTRAINT IF EXISTS bug_reports_erp_id_fkey;
