-- What a student asked for: 'full' (their whole timetable in Google Calendar),
-- 'part' (some classes) or 'off' (no more classes). NULL means never asked.
-- Whoever has classes in their calendar now keeps them up to date.
ALTER TABLE gcal_tokens ADD COLUMN IF NOT EXISTS timetable_sync TEXT
    CHECK (timetable_sync IN ('full', 'part', 'off'));

UPDATE gcal_tokens SET timetable_sync = 'full'
WHERE timetable_sync IS NULL AND erp_id IN (SELECT erp_id FROM gcal_synced_events);
