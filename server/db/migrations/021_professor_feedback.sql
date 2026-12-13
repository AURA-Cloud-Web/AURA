-- Keep teaching feedback separate from courses shared by multiple instructors.
ALTER TABLE campus_entities DROP CONSTRAINT campus_entities_category_check;
ALTER TABLE campus_entities ADD CONSTRAINT campus_entities_category_check
    CHECK (category IN ('course', 'professor', 'food', 'hostel', 'tip'));
INSERT INTO campus_pulse_versions(category) VALUES ('professor') ON CONFLICT DO NOTHING;
