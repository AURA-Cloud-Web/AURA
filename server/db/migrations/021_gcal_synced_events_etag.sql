-- Add optional Google Calendar ETag column on gcal_synced_events so sync_policy="merge"
-- can detect remote user edits and avoid overwriting manual changes in Google Calendar.

ALTER TABLE gcal_synced_events ADD COLUMN IF NOT EXISTS etag TEXT;
