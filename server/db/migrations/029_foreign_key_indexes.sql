-- PostgreSQL does not index the referencing side of a foreign key. Without one, deleting a
-- shared event, a booking, a goal or a timetable row reads the whole table that points at
-- it, and so does the goal monitor when it looks for the open jobs of a goal.
--
-- Partial where the column is usually empty, so the index stays small.
CREATE INDEX IF NOT EXISTS idx_timetable_overrides_master
    ON timetable_overrides (master_id) WHERE master_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_elective_sel_master
    ON student_elective_selections (master_id);
CREATE INDEX IF NOT EXISTS idx_gcal_scheduling_goals_task
    ON gcal_scheduling_goals (active_task_id) WHERE active_task_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_gcal_monitoring_jobs_goal
    ON gcal_monitoring_jobs (goal_id, status);
CREATE INDEX IF NOT EXISTS idx_gcal_goal_notifications_goal
    ON gcal_goal_notifications (goal_id) WHERE goal_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_gcal_appointments_task
    ON gcal_appointments (task_id) WHERE task_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_gcal_notifications_booking
    ON gcal_notifications (booking_id) WHERE booking_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_gcal_notifications_goal
    ON gcal_notifications (goal_id) WHERE goal_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_gcal_notifications_shared_event
    ON gcal_notifications (shared_event_id) WHERE shared_event_id IS NOT NULL;
