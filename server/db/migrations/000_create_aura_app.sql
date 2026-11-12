-- Later migrations grant privileges to this role. Runtime login is configured
-- separately; a fresh database only needs the privilege-bearing NOLOGIN role.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'aura_app') THEN
        CREATE ROLE aura_app NOLOGIN;
    END IF;
END
$$;
