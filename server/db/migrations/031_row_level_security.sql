-- Row level security on every table.
--
-- Supabase publishes the public schema through its Data API. Until now the only thing
-- that kept those tables closed was the missing grant (see 015): one GRANT by mistake
-- would have opened a table whole. With row level security on, a role that has no policy
-- here sees no rows even then.
--
-- The role that runs these migrations owns the tables, and PostgreSQL does not apply row
-- level security to an owner. The backend connects as that role, so this cannot lock it
-- out. For the tables that hold one person's private data it steps down to aura_app and
-- names the person (db/connection.py, as_person), and then the policies below apply:
-- a query that forgot its WHERE clause still returns nothing of anybody else.
-- Give up instead of making visitors queue behind a lock. Render then keeps the version
-- that is running, and the next deploy tries again.
SET LOCAL lock_timeout = '10s';

DO $$
DECLARE
    item   record;
    person constant text := $q$coalesce(current_setting('aura.person', true), '')$q$;
BEGIN
    FOR item IN
        SELECT t.relname AS name, p.owner_column
        FROM pg_class t
        LEFT JOIN (VALUES
            ('chat_history',         'subject'),
            ('user_memories',        'account'),
            ('user_tracking_flags',  'erp_id'),
            ('user_llm_keys',        'erp_id'),
            ('user_llm_key_entries', 'erp_id')
        ) AS p(name, owner_column) ON p.name = t.relname
        WHERE t.relkind IN ('r', 'p')
          AND t.relnamespace = current_schema()::regnamespace
          AND NOT t.relrowsecurity
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', item.name);
        IF item.owner_column IS NULL THEN
            -- Shared tables. What aura_app may do with them is set by its grants.
            EXECUTE format('CREATE POLICY aura_app_access ON %I TO aura_app USING (true) WITH CHECK (true)',
                           item.name);
        ELSE
            -- No name set means a job that works for everybody, such as a key's usage count.
            EXECUTE format(
                'CREATE POLICY aura_app_own_rows ON %I TO aura_app USING (%s IN ('''', %I)) WITH CHECK (%s IN ('''', %I))',
                item.name, person, item.owner_column, person, item.owner_column);
        END IF;
    END LOOP;
END $$;

-- Let the backend's own role step down to aura_app. A managed host can refuse this. The
-- backend then says so in its log and keeps relying on the WHERE clauses alone.
DO $$
BEGIN
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO aura_app', current_schema());
    IF current_user <> 'aura_app' THEN
        GRANT aura_app TO CURRENT_USER;
    END IF;
EXCEPTION WHEN insufficient_privilege THEN
    RAISE WARNING 'aura_app could not be granted to %: per-person row security stays off', current_user;
END $$;
