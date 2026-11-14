ALTER TABLE query_trace_logs
    ADD COLUMN IF NOT EXISTS diagnostics JSONB NOT NULL
    DEFAULT '{"attempts": [], "degraded": []}'::jsonb;
