-- The term a student's section was saved for. In another term the section, lab group,
-- year and semester are not used, and the student is asked for the section again.
ALTER TABLE user_identity_map ADD COLUMN IF NOT EXISTS cohort_term TEXT;

-- What was saved so far is from the academic year 2026-27. An even semester runs in winter.
-- An account older than that year may hold a section from before it.
UPDATE user_identity_map SET cohort_term = CASE
        WHEN created_at < '2026-07-01' THEN 'Before 2026-27'
        WHEN current_sem % 2 = 0 THEN 'Winter 2026-27'
        ELSE 'Autumn 2026-27' END
WHERE cohort_term IS NULL AND current_sem IS NOT NULL;
