# Corpus temporal and conflict audit — 31 December 2026 (IST)

Scope: source tree at main `761cae38e5272d1f6358c8bed94bf3b7d73421f9`, plus the reviewed corrections in this PR. This is a **source-data** audit, distinct from retrieval ranking changes. No production index, site or student record was accessed or changed.

## Coverage and limits

All 1,650 tracked files under `data/` were parsed locally twice (before and after corrections): 1,642 Markdown, 3 spreadsheets (every sheet and cell), 2 JSON, 1 PDF with a text layer, 1 text file and 1 extensionless supporting file. Two Markdown files are non-document supporting material. The existing strict auditor found 1,640 documents, **zero YAML or authorization issues**; it flagged nine near-duplicate pairs for review. The scanner counts date and academic-year patterns, numbers/currencies, programme mentions, percentages, contact and link patterns, and admissions, academic, fee, policy, hostel, event, placement, campus-calendar and contact terms.

Before edits the temporal scan produced 27 source-URL groups, 69 normalized-title groups, one exact normalized-body group and 67 public non-archival numeric-claim groups (164 candidate groups). The grouping is a heuristic, not proof of contradictions: a common intranet URL is often not a unique document source, two semester versions are legitimately different, and fee or credit rows can describe different programmes. Reviewed group patterns and high-risk candidate passages in context; cross-checked official sources for confirmed corrections. Eighteen source files changed; seven additional primary files are explicitly marked checked/retained in the final per-file manifest. Other files were automated-scan-only at file-level; candidate-group inspection is not individual claim validation. No assertion that all claims in all files are correct, or that the live corpus exactly matches the checkout.

Full per-file manifests (paths, hash, parsing status, topic counts, and review disposition) and candidate locations are intentionally generated **locally/internal only** per `docs/incremental-ingestion.md`; never publish a catalogue of restricted material. Reproduce:

```sh
# Python environment with PyYAML, openpyxl; system pdftotext.
python scripts/audit_temporal_conflicts.py --manifest /tmp/aura-temporal-manifest.csv --candidates /tmp/aura-temporal-candidates.json
python scripts/audit_corpus.py --strict --near-duplicates --output /tmp/aura-internal-audit.json
```

The final scan still has 164 candidate groups (26 shared source URL, 69 normalized title, two identical-body and 67 differing numeric groups). Remaining candidates deliberately are **not** deleted automatically. Equal body in the two obsolete placement summaries now is intentional: the source alias collector can consolidate identical content with the same audience/scope.

## Verified changes and source hierarchy

| Source path relative to `data/` | Removed/superseded | Retained or corrected; evidence |
|---|---|---|
| `administration/ugc/ugc_proforma_for_inspection_2025.md` | Two corrupted fee/Board OCR blocks excluded from active chunks using the existing balanced OCR mask. The flattened historical Annexure XVIII row mixes M.Sc. (AA) ₹65,000 with other programme figures. | Preserve raw OCR and original provenance; refer to direct [2026 domestic admission page](https://www.daiict.ac.in/index.php/node/346), [2024 brochure](https://www.daiict.ac.in/sites/default/files/other-files/Brochure_BTech-ICT_24.pdf) and [21st Board minutes, p.5](https://www.daiict.ac.in/sites/default/files/other-files/21st-BOG_Minutes-of-Meeting.pdf#page=5) for correctly scoped facts. The latter distinguishes ₹65,000 old MSc AA from B.Tech ₹150,000 revised 2024 rate. |
| `policies/fees_and_aid/fee_structure.md` | Incorrect/currently misleading 2025-26 title and blended fee table. | Current **published 2026 admission** rates separated by All India/Gujarat and DAFS. ₹192,500 tuition, ₹2,500 registration per semester for domestic B.Tech; one-time caution and hostel separate. [All India](https://www.daiict.ac.in/undergraduate-admissions-all-india-category), [Gujarat](https://www.daiict.ac.in/undergraduate-admissions-gujarat-category), [DAFS](https://www.daiict.ac.in/undergraduate-admissions-nri-and-foreign-national-category). Not an enrolled student's individual invoice. |
| `policies/fees_and_aid/refund_withdrawal_policy.md` | Removed unsupported percentage table and classes-start anchor, including invented later refund tier. | [UGC 2025-26 policy](https://www.ugc.gov.in/pdfnews/1857727_Fee-Refund-Policy-2025-26.pdf) anchors its general framework to formally notified last admission date. No exact 2026-27 amount without confirming the applicable session circular. Admission withdrawal, course withdrawal and deposits distinct. |
| `policies/fees_and_aid/scholarships_financial_aid.md` | Unverified blanket income bracket, no-backlog/disciplinary criteria and uniform disbursement/renewal/method claims. | Individual official [scholarships](https://www.daiict.ac.in/scholarships-admission-programs-of-study) and [Cybage Khushboo scheme](https://daiict.ac.in/ugpg-cybage-khushboo-scholarships) scoped by programme, eligibility and cohort. |
| `policies/academic/attendance_policy.md` | Universal 80% and unsupported grade rule, unscoped credit total. | The B.Tech ICT academic requirements effective 2021-22 allow instructors to set at least 80% mandatory; the course's published policy governs and 154 credits are only the specified B.Tech ICT cohort, not all degrees. |
| `policies/academic/late_registration_and_course_adjustment_fine_policy.md` | Current-looking fine schedule heading. | Preserve authoritative dated 24 Feb 2014 notice, identify historical rates in headings; no evidence of a newer schedule, confirm current fines before giving a bill. |
| `policies/campus_life/library_usage_policy.md` | Contradictory no-overnight claim and blanket bound-volume borrowing period. | Official [RC borrowing](https://rc.daiict.ac.in/borrowing-rc-materials/), [books](https://rc.daiict.ac.in/books/) and circulation pages: 3-day nonrenewable short loans, category-specific privileges and separate overdue tiers. |
| `admissions/phd_admissions/admission_phd.md` | Removed expired degree-proof dates copied into winter eligibility from an earlier cycle. | [PhD admissions](https://www.daiict.ac.in/admission-phd) still has conflicting text; winter degree-completion/proof deadline remains unverified. Keep separately published NOC deadline and winter dates. |
| `student_services/admissions.md` | Removed expired August 2026 vacancy/merit-list status as current-like notice. | Current status is on [admissions hub](https://www.daiict.ac.in/admissions) and official portal. No guessed 2027 opening or deadline. |
| `placements/placement_cell.md` | Removed stale officeholder and contacts from current roster's explanatory note. | [Live Placement Cell](https://www.daiict.ac.in/placements) lists Prof. Yash Agrawal and Prof. Saurabh Tiwari in the current roles. |
| `placements/reports/iprs_report_2023_24.md`, `placements/reports/iprs_report_2023_24_v2.md` | Redundant inaccurate copied staff rosters, unofficial aggregate statistics, and claim that public reports are internal. | Replaced with source directories linking exact official [UG report](https://www.daiict.ac.in/sites/default/files/other-files/DAU-UG-Placement-Report-2023-2024.pdf) and [PG report](https://www.daiict.ac.in/sites/default/files/other-files/DAU-PG-Placement-Report-2023-2024.pdf); actual dated report data preserved elsewhere in the corpus. Stable paths and access retained. |
| `placements/reports/placement_statistics_2025_26.md` | Removed current-looking roster headings. | Preserve dated placement results and historical roster as printed, explicitly marked not latest. Use live Placement Cell/governance for current roles. |
| `student_services/contact/location_contact.md`, `infrastructure/medical_facility.md` | Superseded Executive Registrar in current administrative contact lists. | [Academic Council](https://www.daiict.ac.in/academic-council) lists Prem Kumar Chopra; current phone not independently confirmed, link to [directory](https://www.daiict.ac.in/executive-registrar). Emergency dispatch facts unchanged. |
| `student_services/medical_assistance_sop.md` | Current-looking January 2026 administrative roster heading. | Retain dated original SOP; current officeholder directory separately. |
| `student_services/calendars/academic_calendar.md`, `student_services/calendars/academic_calendar_2026_27_detailed.md` | Vague Synapse and project dates, inaccurate 2025-26 status, omitted provisional qualification. | [Official calendar](https://www.daiict.ac.in/index.php/node/56) confirms 26 Feb 2027 and specific project dates; winter/summer calendar tentative, historical 2025-26 elapsed. |

## Deliberately unresolved or retained

- Current continuing-student fees and session-specific refund rates depend on Finance Office notice, admission cohort, semester and category; admission prices or old inspection schedules cannot establish a student's bill.
- Two primary sources give different doctor consultation slots; the current Medical Centre must confirm. No guessed schedule or change to emergency dispatch.
- Valid old academic requirements/offerings, archived faculty/committee rosters, prior placement audit reports, events and meeting minutes remain necessary for historical and cohort questions. Date-qualified records are not intrinsically wrong.
- The duplicated raw PDF/text extraction is supporting material; leave both. Similar programme-specific rows cannot be deduplicated across degree, cohort, category or semester without matching scope.
- Old registration fines do not have a verified replacement, PhD winter proof deadline conflicts on the source itself, and a next-session circular is not confirmed. Do not fabricate updated values.
- Restricted materials are scanned only within the authorised checkout; unresolved claims without independently accessible evidence are left unchanged. No widened authorization, restricted information quoted or additional external publication.
- Golden evaluation inputs updated only where old answer expectations were disproven. Recorded historical evaluation results remain untouched.

## Offline validation

- 24 regression/ingestion/incremental-bundle tests passed using the existing offline tokenizer fixtures. The actual production chunker excludes the malformed ₹65,000 tables and retains the independently scoped fee source.
- Existing strict corpus structural audit: 1,640 documents; no issues. All 1,650 tracked files parsed successfully before and after.
- Ran the actual incremental-preparation entrypoint against temporary copies of the existing sealed bundle with an offline test tokenizer. Prepared 27,669 unique chunks covering 1,639 canonical sources and one alias. The rehearsal would upsert 1,738 and retire 1,740, with an estimated 385,150 embedding tokens (illustrative, actual production tokenizer can differ). No vectors generated or provider contacted. The old OCR amount was absent in staged UGC passages.
- No live end-to-end LLM response or production Pinecone publish was run.

## Rollout

These are source-only edits. The project intentionally stages the incremental retrieval bundle after a merge to main (see `docs/incremental-ingestion.md`), prepares metadata/entity index without embeddings, then publishes the delta through its separately credentialed workflow. Existing sealed artifacts still reflect the old corpus; do not hand-edit their hashes, publish provider vectors or expect a live answer to change before the prepared bundle is deployed and synchronized. This PR opened for review, not production deployment.
