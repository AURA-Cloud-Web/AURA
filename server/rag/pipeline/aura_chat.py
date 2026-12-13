"""Shared chat responses and greeting detection."""

import re

GENERIC_DENIAL = (
    "I'm not able to retrieve that information. "
    "If you believe you should have access to this data, "
    "please contact the Academic Office."
)

ACADEMIC_SCOPE_UNAVAILABLE_RESPONSE = (
    "I don't have your academic programme details on file yet, so I can't "
    "automatically select your curriculum. Include your programme and admission year "
    "in the question, or ask the university to check your programme mapping."
)

RETRIEVAL_FAILURE_RESPONSE = (
    "I could not find specific information about that in the university's knowledge base. "
    "For accurate details, please visit <https://www.daiict.ac.in> or contact the "
    "relevant office directly."
)

PERSONAL_DATA_SYSTEM_ADDENDUM = """
------------------------------------------------------------
PERSONAL DATA IN CONTEXT
------------------------------------------------------------
When the context contains a <personal_data> block, this is live,
real-time data from DAU's ERP system for the logged-in user.

- Always present personal data as current fact, not a retrieved excerpt.
  Say "Your current CGPA is 8.34" not "According to the retrieved document..."
- Never quote sources for personal data — there is no URL to link to.
- Never speculate about what the personal data means beyond what is stated.
  "Your attendance in IT205 is 68.2%" is correct.
  "You may fail IT205 due to attendance" is speculation — do not add this.
- If the <personal_data> block is present but a field the user asked about
  is missing from it, say clearly that this specific data is not available
  in your current access rather than guessing.
"""


_GREETING_PHRASES = (
    "have a nice day", "have a good day", "introduce yourself", "what can you do",
    "what can you help me with", "what can you help with", "how can you help",
    "what can you help a faculty member with", "what can you help a student with",
    "what are your capabilities",
    "good afternoon", "good morning", "good evening", "good night", "how are you",
    "who are you", "who is aura", "what is aura", "thank you", "thanks aura",
    "see you", "greetings", "goodbye", "cheers", "hello", "thanks", "hola",
    "menu", "intro", "help", "hey", "bye", "cya", "hi",
)
_GREETING_FILLER = {"aura", "there", "so", "much", "a", "lot", "again", "ok", "okay", "please"}
_GREETING_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p in _GREETING_PHRASES) + r")\b"
)


def is_greeting_or_meta(query):
    # A greeting only when nothing but greeting words remain: "hi what is the
    # fee" or "help with hostel fees" are real questions, not small talk.
    q = re.sub(r"[^\w\s']", " ", query.lower())
    remainder = _GREETING_RE.sub(" ", q).split()
    if len(remainder) == len(q.split()):
        return False
    return all(word in _GREETING_FILLER for word in remainder)
