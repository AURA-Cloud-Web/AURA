# Winter 2026–27 personal timetable

Replace either workbook here, keeping its filename, sheet name, time grid, weekday columns and cohort headings.

- `lectures.xlsx` uses **Lecture Timetable** (original filename v12, internal heading v9).
- `labs_tutorials.xlsx` uses **Winter 2027 Timetable** (v8).

With `CURRENT_SEMESTER_LABEL=Winter 2026-27`, Render imports both workbooks into the existing timetable tables on backend startup. Merge and deploy file changes to refresh the dashboard. A class keeps its ID when its room, staff, time or weekday changes, and a new slot of an elective goes to everyone who chose it. Removed slots are retired. Changing section or course can require reselecting electives or reapplying overrides.

Use the existing dashboard timetable setup to choose the winter semester, branch, section, groups and electives. Lab and tutorial numbers are independent. Elective lectures without cohort labels use the existing shared elective pool. Practical sessions follow the listed cohorts. Untimed notes and free slots do not create events.
