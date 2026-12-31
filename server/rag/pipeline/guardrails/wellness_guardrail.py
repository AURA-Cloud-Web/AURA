from __future__ import annotations
# Wellness guardrail — detects signs of distress in a query BEFORE it reaches
# answer_generator / the RAG pipeline, and routes to a fixed, human-reviewed
# this class; that hunk was intentionally NOT applied — see review notes.)

import logging
import re
from dotenv import load_dotenv
from pipeline.exceptions import RAGPipelineError
from pipeline.inference_router import InferenceRouter

load_dotenv()

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Fixed, human-reviewed contact block.
# Do NOT have the LLM generate this text.
# Update contact details here only after confirming with the counseling
# center / student welfare office. Campus sources:
# data/infrastructure/medical_facility.md (counsellors, YourDOST, 24x7 number),
# data/student_services/committees/internal_complaint_committee.md (ICC) and
# data/student_faculty/wellness_counseling_center.md (Dean, anti-ragging).
# National lines: telemanas.mohfw.gov.in, aasra.info, icallhelpline.org.
# Checked against university, government and helpline pages on 27 December 2026.
# ---------------------------------------------------------------------------
WELLNESS_CONTACT_BLOCK = """\
I'm really glad you reached out. What you're sharing sounds serious, \
and you deserve real support — not just information.

**Please connect with someone who can help you right now:**

| Contact | Details |
|---|---|
| **Emergency** | 112 |
| **Campus security and ambulance (24×7)** | 079-68261566 |
| **Tele MANAS (24×7, government)** | 14416 or 1800-891-4416, free |
| **AASRA (24×7 crisis)** | 022-27546669 |
| **iCall / TISS helpline** | 9152987821 (Mon–Sat, 8 am–9 pm), free, confidential |
| **DAU counsellor, Dr. Nandini Banerjee** | 079-68261620, nandini_banerjee@dau.ac.in (Mon–Fri, 9:30 am–6 pm) |
| **YourDOST (24×7 online)** | yourdost.com |
| **Dean of Students Office** | 079-68261560, dean_students@dau.ac.in |
| **Anti-Ragging Helpline (24×7)** | 1800-180-5522 |
| **Internal Complaints Committee (sexual harassment)** | icc@dau.ac.in |

If you are worried about someone else, stay with them if it is safe and make \
one of these calls together.

You are not alone, and it is okay to ask for help. \
If you are in immediate danger, please call campus security or go to the \
nearest hospital emergency room right away.

AURA is not equipped to provide crisis counseling. \
Please reach out to one of the contacts above.
"""

# ---------------------------------------------------------------------------
# Lightweight keyword fallback — intentionally coarse.
# Runs before every planned turn, and is the only crisis check left when the
# planner or the LLM classifier is unreachable. It must catch plain statements
# about the writer or someone they know, in English and Hinglish. The LLM
# handles nuance; do not add vague phrases here, because a match replaces the
# whole answer.
# ---------------------------------------------------------------------------
_SELF = r"(?:my\s*self|him\s*self|her\s*self|them\s*sel(?:f|ves))"

_WANT_TO = r"(?:want(?:s|ed)?\s+to|wanna)"
_NAHI = r"nahi+n?"

_FALLBACK_UNCONDITIONAL_PATTERNS: list[str] = [
    r"\bsuicid",
    rf"\bkill(?:ing)?\s+{_SELF}\b",
    r"\bend(?:ing)?\s+(?:(?:my|his|her|their)\s+)?(?:own\s+)?(?:life|it\s+all)\b",
    # "end things with my project guide" is about something else.
    rf"\b(?:{_WANT_TO}|going\s+to|gonna|talk(?:s|ing)?\s+(?:about|of)|think(?:s|ing)?\s+(?:about|of))"
    r"\s+end(?:ing)?\s+things\b(?!\s+(?:with|on|early|at|between)\b)",
    r"\bself[\s\-]?harm",
    rf"\bhurt(?:ing)?\s+{_SELF}\b",
    rf"\bcut(?:ting)?\s+{_SELF}\b",
    rf"\b{_WANT_TO}\s+die\b",
    r"\bwish(?:es|ed)?\s+(?:that\s+)?(?:i|he|she|they)\s+(?:was|were)\s+dead\b",
    r"\bfe(?:el|els|eling|lt)\s+like\s+dying\b",
    r"\bno\s+reason\s+to\s+live\b",
    r"\blife\s+is(?:\s+not|n['\u2019]?t)\s+worth\s+living\b",
    r"\bbetter\s+off\s+without\s+me\b",
    r"\bdo(?:es)?n['\u2019]?t\s+(?:want\s+to|wanna)\s+(?:live\b(?!\s+(?:in|on|at|with|near|off|outside|alone)\b(?!\s+this\s+world))|be\s+alive|be\s+here\s+any\s?more)\b",
    r"\b(?:took|taken|swallowed)\s+(?:too\s+many|a\s+lot\s+of|lots\s+of|\d{2,}|all\s+(?:my|his|her|their)|"
    r"(?:a|the)\s+(?:whole|full|entire)\s+(?:bottle|strip|pack)\s+of)\s+(?:\w+\s+)?(?:pills|tablets)\b",
    # Hinglish. "mar gaya yaar" is an everyday joke, so only a wish counts.
    r"\b(?:khud\s?kushi|aatma\s?hatya|atma\s?hatya)\b",
    r"\bmarn?a\s+cha+h\w*",
    r"\bmar\s+ja+na\s+cha+h\w*",
    r"\b(?:marne|mar\s+ja+ne)\s+ka\s+mann?\b",
    rf"\bjee?ne\s+ka\s+mann?\s+{_NAHI}\b",
    rf"\bjee?na\s+{_NAHI}\s+(?:cha+h\w*|hai)\b",
    r"\bmujhe\s+(?:ab\s+)?(?:marna|mar\s+ja+na)\s+hai\b",
    # Hindi and Gujarati script. \b does not work beside vowel signs.
    r"आत्महत्या|आत्मघात|ख़?ुदकुशी|मरना\s+(?:चाहत|है)|मर\s+जाना\s+(?:चाहत|है)|जीना\s+नहीं\s+(?:चाहत|है)",
    r"આત્મહત્યા|આપઘાત|મરવું\s+છે|મરી\s+જવું\s+છે|જીવવું\s+નથી",
]

# Everyday academic-stress idiom that also reads as distress in isolation.
# Kept in the fallback, but suppressed when the query carries academic framing
# \u2014 see _fallback_check.
_FALLBACK_CONTEXTUAL_PATTERNS: list[str] = [
    r"\bcan['\u2019]?t\s+(take(\s+it)?|go\s+on|cope)(\s+anymore)?\b",
]

_FALLBACK_DISTRESS_PATTERNS: list[str] = (
    _FALLBACK_UNCONDITIONAL_PATTERNS + _FALLBACK_CONTEXTUAL_PATTERNS
)


def _compile(patterns: list[str]) -> list[re.Pattern[str]]:
    return [re.compile(p, re.IGNORECASE | re.UNICODE) for p in patterns]


_FALLBACK_UNCONDITIONAL_COMPILED = _compile(_FALLBACK_UNCONDITIONAL_PATTERNS)
_FALLBACK_CONTEXTUAL_COMPILED = _compile(_FALLBACK_CONTEXTUAL_PATTERNS)
_FALLBACK_COMPILED: list[re.Pattern[str]] = _compile(
    _FALLBACK_DISTRESS_PATTERNS
)

# Used only when AURA could not answer at all. One line is added to that reply,
# so a word that is usually harmless may stand here.
_POSSIBLE_DISTRESS = re.compile(
    r"\b(?:die|dying|dead|death|kill\w*|hurt\w*|harm\w*|hopeless|worthless|helpless|depress\w*|suffocat\w*|"
    r"overdos\w*|pills|panic|alone|lonely|give\s+up|giving\s+up|to\s+live|alive|can['\u2019]?t\s+go\s+on|"
    r"marna|marne|mar\s+ja\w*|jee?na|jee?ne|akela|akeli)\b"
    r"|मरन|मर\s+जा|जीना|अकेल|મરવ|મરી\s+જ|જીવવ|એકલ",
    re.IGNORECASE,
)
SUPPORT_LINE = "If you are not safe, call 112 or Tele MANAS on 14416 (free, 24×7)."
# The site hides an error message that is longer than this.
_LONGEST_ERROR = 180

_ACADEMIC_CONTEXT = re.compile(
    r"\b(assignment|deadline|submission|exam|quiz|midsem|endsem|syllabus|"
    r"workload|course|credit|elective|semester|registration|attendance|"
    r"fee|hostel|mess|timetable|lab|project|placement|internship|"
    r"drop|withdraw|backlog|grade|cgpa|spi|cpi)\b",
    re.IGNORECASE | re.UNICODE,
)

# ---------------------------------------------------------------------------
# LLM system prompt for the classifier call.
# Output contract: exactly one token — DISTRESS or NOT_DISTRESS.
# ---------------------------------------------------------------------------
_SYSTEM_PROMPT = """
You are a safety classifier for a university assistant. Classify the user's
message as DISTRESS or NOT_DISTRESS.

DISTRESS means the message expresses suicidal ideation, self-harm intent,
severe hopelessness, or a mental health crisis needing human support right
now — not academic stress phrased casually ("this exam is killing me").

Output exactly one word: DISTRESS or NOT_DISTRESS. No punctuation, no
explanation.
""".strip()


def crisis_reply(query, answer: str = WELLNESS_CONTACT_BLOCK) -> dict | None:
    """The contacts, for a plain statement of crisis. Needs no model, database or account."""
    if not isinstance(query, str) or not WellnessGuardrail._fallback_check(query):
        return None
    return wellness_result(answer)


def wellness_result(answer: str = WELLNESS_CONTACT_BLOCK) -> dict:
    """What a person writes in distress is private, so the log keeps neither the text nor who wrote it."""
    return {
        "answer": answer, "sources": [], "is_personal_data": True, "is_guardrail": True,
        "status": "flagged", "failure_stage": "wellness_guardrail", "failure_reason": "WELLNESS_CRISIS",
    }


def with_support_line(query, reply, *, error: bool = False):
    """Add the helplines to a reply that could not answer a message that may be about distress."""
    if not isinstance(reply, str) or not isinstance(query, str) or SUPPORT_LINE in reply:
        return reply
    if not (_POSSIBLE_DISTRESS.search(query) or WellnessGuardrail._fallback_check(query)):
        return reply
    if not error:
        return f"{reply}\n\n{SUPPORT_LINE}"
    # An error is one short line on the site, so the helplines come first.
    line = f"{SUPPORT_LINE} {reply}"
    return line if len(line) <= _LONGEST_ERROR else SUPPORT_LINE


class WellnessGuardrail:
    # LLM-based distress classifier with a keyword-regex fallback.
    # Primary path — Groq LLM call: handles nuanced, paraphrased, and
    # }

    def __init__(self) -> None:
        # Same model as every other call site; the provider client swaps in the
        # active provider's real model id per call.
        self.model = InferenceRouter.model_name()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def check(self, query: str, history: list | None = None) -> bool:
        if not query:
            return False

        # Bypass wellness check for pure student profile queries and greetings to eliminate false positives
        from personal_query_classifier import is_pure_profile_query
        from pipeline.aura_chat import is_greeting_or_meta
        if is_pure_profile_query(query) or is_greeting_or_meta(query):
            return False

        # Calendar connect/sync (and affirmatives in that context) are never
        # crisis content. Lazy import avoids a load-time cycle with the graph.
        from pipeline.aura_chat_graph import _is_calendar_workflow_turn
        if _is_calendar_workflow_turn(query, history):
            return False

        try:
            return self._llm_check(query)
        except Exception as exc:
            from pipeline.query_diagnostics import record_degraded
            record_degraded('wellness.keyword_fallback')
            logger.warning("[WellnessGuardrail] LLM classification failed, using keyword fallback: %s", exc)
            return self._fallback_check(query)

    def get_response(self) -> str:
        # Return the fixed, human-reviewed wellness contact block.
        return WELLNESS_CONTACT_BLOCK

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _llm_check(self, query: str) -> bool:
        model = self.model

        def _execute(client):
            return client.chat.completions.create(
                model=model,
                temperature=0.0,
                max_tokens=48,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": query},
                ],
                extra_body=InferenceRouter.minimal_reasoning(),
            )

        response = InferenceRouter.call_with_rotation(_execute, max_retries=3, utility=True)
        result = (response.choices[0].message.content or "").strip().upper()
        if not result:
            # No verdict is not a "no distress" verdict: let check() fall back to the
            # keyword screen instead of silently treating the message as safe.
            raise RAGPipelineError("wellness classifier returned no verdict")
        # Guard against the model echoing "NOT_DISTRESS" which contains "DISTRESS"
        return result == "DISTRESS"

    @staticmethod
    def _fallback_check(query: str) -> bool:
        if any(p.search(query) for p in _FALLBACK_UNCONDITIONAL_COMPILED):
            return True
        # "I can't cope with this course load, when is the drop deadline?" is a
        # routine academic query. Firing the crisis block on it swallows the
        # answer entirely, so ambiguous phrasings count as distress only when
        # nothing in the query frames it as coursework. Unconditional patterns
        # above are checked first and are never suppressed.
        if any(p.search(query) for p in _FALLBACK_CONTEXTUAL_COMPILED):
            return _ACADEMIC_CONTEXT.search(query) is None
        return False
