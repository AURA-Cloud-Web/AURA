# Row level security

Every table has PostgreSQL row level security on, from
[migration 031](../server/db/migrations/031_row_level_security.sql). It protects two things.

**Supabase's Data API.** Supabase publishes the `public` schema to the roles `anon` and
`authenticated`. They have no grants and no policies, so a grant made by mistake still shows them
no rows.

**One person's private rows.** The backend owns the tables, and PostgreSQL does not apply row level
security to an owner. So for private data the code steps down to the role `aura_app` for one
transaction and names the person:

```python
with as_person(erp_id), get_conn() as conn:
    ...
```

Inside, the database returns and changes only that person's rows, also when a query has no `WHERE`
clause.

| Table | Whose row it is |
|---|---|
| `chat_history`, `user_profiles` | `subject`, the email |
| `user_memories` | `account`, the memory key |
| `user_tracking_flags`, `user_llm_keys`, `user_llm_key_entries` | `erp_id` |

The other tables are used across people: bookings, availability, shared events, reminders, the
admin pages. There `aura_app` may see every row that its grants allow, and the routes check who is
asking.

## Adding a table

Turn it on in the table's own migration. CI fails when a table has none.

```sql
ALTER TABLE my_table ENABLE ROW LEVEL SECURITY;
CREATE POLICY aura_app_access ON my_table TO aura_app USING (true) WITH CHECK (true);
```

## If the log says that per-person row security is off

The database refused `GRANT aura_app TO <the backend's role>`. The app keeps working on its `WHERE`
clauses. Run that grant as a role that may, then restart the backend. `AURA_ROW_SECURITY=false`
turns the per-person part off by hand.
