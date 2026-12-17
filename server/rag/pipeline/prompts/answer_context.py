"""Phase 5 answer instructions, enabled by AURA_RAG_QUALITY_GUARDS."""

DATE_CONTEXT = """Current university date: {date} ({weekday}, IST / UTC+05:30).
Resolve next/upcoming relative to this date. It is not evidence for a university
event or deadline: use only dated documents, and say when no future date is found.
"""

CITATION_REMINDER = """Before finishing, cite every document-supported university
fact with its numeric <doc id>, using [1] or [1, 2]. Do not invent ids or cite
unrelated documents. If the documents do not support an answer, say so.
Use a year only when the source identifies it. If undated sources disagree,
give each source's figure with its citation and leave their order in time unknown.
For fee questions, name the fee type (application, counselling, tuition, or deposit) —
if the user did not specify which, list each fee type found — and list the
component parts when a source splits a total; keep answers focused on the requested fee.
"""
