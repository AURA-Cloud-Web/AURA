-- A dashboard preference must never change a student's institutional department.
ALTER TABLE user_identity_map ADD COLUMN IF NOT EXISTS timetable_dept TEXT;
ALTER TABLE timetable_master ADD COLUMN IF NOT EXISTS workbook_managed BOOLEAN NOT NULL DEFAULT FALSE;
