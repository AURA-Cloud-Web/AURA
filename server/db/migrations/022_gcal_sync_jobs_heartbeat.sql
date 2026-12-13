-- Add optional heartbeat_at column on gcal_sync_jobs so active long-running syncs stay alive
-- while crashed workers expire accurately.

ALTER TABLE gcal_sync_jobs ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ;
