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
