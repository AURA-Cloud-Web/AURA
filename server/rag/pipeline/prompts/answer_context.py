"""Phase 5 answer instructions, enabled by AURA_RAG_QUALITY_GUARDS."""

DATE_CONTEXT = """Current university date: {date} ({weekday}, IST / UTC+05:30).
Resolve next/upcoming relative to this date. It is not evidence for a university
event or deadline: use only dated documents, and say when no future date is found.
"""

CITATION_REMINDER = """Before finishing, check:
- Every university fact has its document id straight after it, as [1] or [1][2]. Use only ids shown above.
- Every part of the user's message is answered, or named as not found.
- Years appear only where a document states them. If undated sources disagree, give each figure with its citation.
- For fees, name the fee type (application, counselling, tuition, deposit). If the user did not say which, list each fee type found, and give the component parts when a source splits a total. Keep the answer focused on the requested fee.
- The reply is in the user's language and requested form.
"""
