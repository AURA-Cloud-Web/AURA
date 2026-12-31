-- Bootstrap a verified, active directory identity using psql 15 or later.
-- Set AURA_ADMIN_EMAIL and AURA_ADMIN_ERP_ID privately before running
-- psql "$AUTH_DB_URL" -X -f server/db/scripts/grant_admin_access.sql
-- The person must sign out and sign back in after the grant.
\set ON_ERROR_STOP on
\getenv admin_email AURA_ADMIN_EMAIL
\getenv admin_erp AURA_ADMIN_ERP_ID
BEGIN;
-- RETURNING with gset requires exactly one match. On a mismatch psql stops
-- and the open transaction rolls back. Never reassign a directory identity.
UPDATE user_identity_map
   SET role = 'admin'
 WHERE email = lower(trim(:'admin_email')) AND erp_id = trim(:'admin_erp')
   AND is_active AND trim(:'admin_email') <> '' AND trim(:'admin_erp') <> ''
RETURNING erp_id AS verified_erp \gset
INSERT INTO role_bindings (erp_id, binding, granted_by)
VALUES (:'verified_erp', 'admin_staff', 'bootstrap')
ON CONFLICT DO NOTHING;
COMMIT;
