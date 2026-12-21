# AURA knowledge base (`data/`)

Every Markdown file here is indexed for retrieval, except files named `README.md`.
The top-level folder is what the query planner routes to, so put each file in the folder a user's question would point at.

## Where files go

| Folder | What belongs there |
| --- | --- |
| `academics/` | Programmes, curricula, course policies (`course policies/<term>/<year>/`), academic rules, timetables (`timetable/`, `lab/`), academic calendar, accreditation |
| `admissions/` | Eligibility, applications, fees, scholarships (`scholarships/`), PhD fellowship forms (`phd_admissions/`) |
| `administration/` | Institutional reports, NAAC/UGC/NIRF submissions, offices; tenders and purchase notices go in `administration/procurement/` |
| `governance/` | Statutory bodies and officers (Board of Governors, President, Director General, Deans, organogram), the DA-IICT Act and UGC notifications |
| `policies/` | Every institutional policy, SOP and regulation, whichever office issued it |
| `careers/` | Job openings and recruitment pages |
| `placements/` | Placement cell, placement reports and statistics |
| `faculty/` | Faculty profiles: `regular/`, `adjunct/`, `international_adjunct/`, `distinguished/`, `professor_of_practice/` |
| `alumni/` | Alumni batch indexes, alumni profiles and the Alumni Connect newsletters |
| `cep/` | Continuing Education Programme courses, workshops and forms |
| `events/`, `news_articles/`, `announcements/`, `notices/`, `achievements/` | Dated communications, each in its own folder |
| `infrastructure/`, `student_services/`, `student_faculty/`, `research/`, `people/` | Campus facilities, student support, student bodies, research, directories |
| `internal_policies/` | Restricted material; access still comes from each file's `authorization` |

## File names

- Lower-case `snake_case`, built from the document title: `tender_ee2526005_renovation_of_basketball_courts_2_nos.md`, not the download URL or a page id.
- Keep the year or academic year in the name when the document is dated (`placement_report_2023_24.md`); the ingester reads it for recency.
- One file per source. When a PDF has a curated summary, keep the summary on top and put the extracted text under `## Full Text of the Source Document` in the same file.
- No `_v2`, `_final` or `(Curated)` markers: replace the older file instead.

## Front matter

```yaml
---
title: "Human-readable title, no breadcrumbs such as 'Policies/' or 'People / Alumni /'"
url: "https://www.daiict.ac.in/..."   # source page or PDF, when known
category: "policies"                  # matches the folder; 'Faculty' only for faculty profiles
scraped_by: "Name"
scraped_date: "YYYY-MM-DD"
authorization: ["public"]             # required; folder names never grant access
---
```

Moving or renaming a file changes its citation path: update references in `server/rag/eval/` and the tests in the same pull request.

## Choosing a subfolder

Keep overview pages at the domain root. Use the existing collection for a series of related records. Check the title, source and audience before choosing a folder. A file can have the same title as another source intended for a different audience.

| Domain | Examples of collections |
| --- | --- |
| Academics | `academic_requirements/` for curricula and credit requirements, `academic_policies/` for general rules, `registration/`, `examinations/`, `projects/`, `contacts/`, `student_rules/` |
| Administration and governance | `administration/rankings/nirf/`, `administration/ugc/`, `administration/reports/`, `governance/leadership/`, `governance/committees/`, `governance/statutory/` |
| Alumni | `batches/` for cohort lists, `profiles/` for individual records, `newsletters/` for Alumni Connect |
| Employment and placements | `careers/faculty_positions/`, `careers/staff_positions/`, `careers/teaching_fellows/`, `placements/reports/` |
| Policies | `academic/`, `campus_life/`, `employment/`, `fees_and_aid/`, `information_governance/`, `conduct_and_grievances/`, `research/` |
| Research and continuing education | `research/labs/`, `research/publications/`, `research/ethics/`, `cep/courses/`, `cep/workshops/`, `cep/forms/` |
| Events and communications | `events/conferences/`, `events/lectures_and_seminars/`, `events/schools/`, `announcements/newsletters/`, `achievements/awards/` |
| Student life | `student_faculty/meetings/`, `student_faculty/events/`, `student_faculty/budgets/`, `student_services/calendars/`, `student_services/orientation/` |

Prefer the academic year printed in the course document or its source URL. Winter 2025 falls in 2024-25. Use `course policies/<term>/undated/` if the year is unknown or `course policies/undated/` if both are unknown. Keep generated timetable and lab files with their importers' input files.

For a move, update any `source_documents` references to the full `data/…` path. Add the old location and file name to `server/rag/pipeline/source_moves.json`. Point all earlier redirects directly at the final location. Add a question with a verifiable passage to `server/rag/eval/regrouped_questions.csv` for each new source directory. Run `scripts/source_catalog.py` against the freshly prepared bundle to check references, coverage, hashes and authorization.
