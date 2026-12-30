# AURA guardrails and layout review

Reviewed main at 6bd01dc. These changes use existing runtime resources and CI. They require no new service, environment variable or migration.

| Item | Assessment and scope |
|---|---|
| 1. PKCE | Google login already inherits PKCE and state checks from NextAuth. The login configuration now requires both explicitly. Calendar authorization is a separate flow. |
| 2. Field permissions | Identity and admin access come from server-side checks. Cohort, elective, timetable edit, key management and admin access request models now reject unknown fields. The authorized admin grant still accepts its declared role. This review covers these write paths only. |
| 3. Archive expansion | The timetable loaders check compressed size (8 MiB), total expanded size (32 MiB) and entry count (512) before parsing a single snapshot. These limits apply to repository workbooks. Public speech and bug-report routes accept audio or images. |
| 4. Worker scaling | Chat admission already bounds concurrency and reports queue waits. Automatic worker scaling could increase hosting costs and provider throttling. Keep capacity fixed until sustained wait data and budget justify scaling. |
| 5. Version column | Calendar tasks and goals have current_revision in migrations 023 and 024. No global schema change. Other resources such as timetable preferences do not gain cross-device conflict detection. |
| 6. Read after write | The cohort hook refreshes without caching after a save. It now ignores late responses to older reads. This addresses a client race within a mounted form. |
| 7. Point-in-time recovery | The database backup workflow defines encrypted nightly dumps and trial restores. Continuous recovery depends on the database provider and plan. Live retention and recovery settings were not verified or changed. |
| 8. Deadlines | Chat already propagates a monotonic deadline. The cohort proxy already bounds backend calls and forwards cancellation. No blanket timeout was added to streams. |
| 9. Rendering | Later public legal sections use content-visibility with an intrinsic size estimate. Chat scroll measurements are unchanged. |
| 10. Idle work | Hover prefetch for citations waits for idle time where supported. Leaving, clicking or unmounting cancels pending work. Opening a citation remains immediate. |
| 11. Container queries | Settings rows switch layout based on the available row width. |
| 12. Zoom | Playwright checks horizontal page overflow at 320 × 256 CSS pixels, equivalent to 1280 × 1024 at 400% zoom, on settings, privacy, terms, login and guest chat. This does not exercise native zoom controls or every page. |
