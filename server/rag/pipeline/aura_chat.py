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


_CAPABILITY_PHRASES = (
    "what can you help a faculty member with",
    "what can you help a student with",
    "what can you help me with",
    "what can you help with",
    "what are your capabilities",
    "introduce yourself",
    "what can you do",
    "how can you help me",
    "how can you help",
    "what do you do",
    "can you help me",
    "menu",
    "intro",
    "help",
)
_IDENTITY_PHRASES = (
    "tell me about yourself",
    "what is your name",
    "what's your name",
    "whats your name",
    "who created you",
    "who built you",
    "who made you",
    "are you a chatbot",
    "are you human",
    "are you an ai",
    "are you a bot",
    "who are you",
    "who is aura",
    "what is aura",
    "what are you",
)
_FAREWELL_PHRASES = (
    "have a nice day",
    "have a good day",
    "good night",
    "take care",
    "see you",
    "see ya",
    "goodbye",
    "bye",
    "cya",
    "tc",
)
_THANKS_PHRASES = (
    "thank you very much for your help",
    "thanks very much for your help",
    "thank you so much for your help",
    "thanks so much for your help",
    "thank you for all your help",
    "thanks for all your help",
    "thank you for all the help",
    "thanks for all the help",
    "thank you for your help",
    "thanks for your help",
    "thank you for everything",
    "thanks for everything",
    "thank you for the help",
    "thanks for the help",
    "thank you for helping",
    "thanks for helping",
    "thank you very much",
    "thank you so much",
    "thanks a lot",
    "thank you",
    "dhanyavaad",
    "dhanyawad",
    "shukriya",
    "thanks",
    "thx",
    "ty",
)
_COMPLIMENT_PHRASES = (
    "you are very helpful",
    "you're very helpful",
    "youre very helpful",
    "you are so helpful",
    "you're so helpful",
    "youre so helpful",
    "you are really good",
    "you are very good",
    "you're very good",
    "youre very good",
    "you are so good",
    "you're so good",
    "you are wonderful",
    "you're wonderful",
    "you are fantastic",
    "you're fantastic",
    "you are brilliant",
    "you're brilliant",
    "you are amazing",
    "you're amazing",
    "youre amazing",
    "you are awesome",
    "you're awesome",
    "youre awesome",
    "you are the best",
    "you're the best",
    "you are helpful",
    "you're helpful",
    "youre helpful",
    "you are great",
    "you're great",
    "youre great",
    "you are smart",
    "you're smart",
    "you are good",
    "you're good",
    "youre good",
    "you are nice",
    "you're nice",
    "aura is the best",
    "aura is very good",
    "aura is awesome",
    "aura is amazing",
    "aura is helpful",
    "aura is great",
    "aura is good",
    "good assistant",
    "nice assistant",
    "best assistant",
    "very helpful",
    "so helpful",
    "bahut badhiya",
    "bahut achha",
    "bahut accha",
    "achha hai",
    "accha hai",
    "mast hai",
    "good work",
    "nice work",
    "great job",
    "good job",
    "nice job",
    "well done",
    "keep it up",
    "good bot",
    "nice bot",
    "best bot",
    "i love aura",
    "i like aura",
    "you rock",
    "love you",
    "love it",
    "liked it",
    "wonderful",
    "fantastic",
    "brilliant",
    "impressive",
    "awesome",
    "amazing",
    "helpful",
    "perfect",
    "superb",
    "saras",
    "nice",
)
_WELLBEING_PHRASES = (
    "how are you doing",
    "how is it going",
    "how's it going",
    "hows it going",
    "how are things",
    "how are you",
    "what's up",
    "whats up",
    "wassup",
    "sup",
)
_GREETING_ONLY_PHRASES = (
    "nice to meet you",
    "good to see you",
    "good afternoon",
    "good morning",
    "good evening",
    "greetings",
    "namaste",
    "cheers",
    "hello",
    "hola",
    "hey",
    "hi",
)
_ACK_PHRASES = (
    "nothing else",
    "makes sense",
    "that's all",
    "thats all",
    "understood",
    "no thanks",
    "all good",
    "alright",
    "got it",
    "great",
    "okay",
    "cool",
    "fine",
    "ok",
)

_GREETING_PHRASES = (
    *_CAPABILITY_PHRASES,
    *_IDENTITY_PHRASES,
    *_FAREWELL_PHRASES,
    *_THANKS_PHRASES,
    *_COMPLIMENT_PHRASES,
    *_WELLBEING_PHRASES,
    *_GREETING_ONLY_PHRASES,
)
_GREETING_FILLER = {
    "aura", "there", "so", "much", "very", "really", "super", "quite",
    "a", "lot", "again", "ok", "okay", "please", "pls", "plz",
    "ji", "bro", "buddy", "mate", "man", "yaar",
}


def _compile_phrase_re(phrases: tuple[str, ...]) -> re.Pattern:
    ordered = sorted(set(phrases), key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(re.escape(p) for p in ordered) + r")\b")


_GREETING_RE = _compile_phrase_re(_GREETING_PHRASES)
_ACK_RE = _compile_phrase_re(_ACK_PHRASES)
_CATEGORY_RES = (
    ("capability", _compile_phrase_re(_CAPABILITY_PHRASES)),
    ("identity", _compile_phrase_re(_IDENTITY_PHRASES)),
    ("farewell", _compile_phrase_re(_FAREWELL_PHRASES)),
    ("thanks", _compile_phrase_re(_THANKS_PHRASES)),
    ("compliment", _compile_phrase_re(_COMPLIMENT_PHRASES)),
    ("wellbeing", _compile_phrase_re(_WELLBEING_PHRASES)),
    ("greeting", _compile_phrase_re(_GREETING_ONLY_PHRASES)),
    ("acknowledgment", _ACK_RE),
)

_GREETING_RESPONSES = {
    "capability": (
        "I can help you with Dhirubhai Ambani University (DAU) academics, schedules, and campus information, including:\n"
        "- **Timetable & Calendar**: View your personal timetable or teaching schedule, find free slots, create study plans, manage goals, sync to Google Calendar, and book or manage faculty office-hour appointments.\n"
        "- **University Information**: Programmes, curriculum, academic calendar, policies, hostel rules, admissions, and faculty directory.\n\n"
        "How can I assist you today?"
    ),
    "identity": (
        "I am AURA, the official AI assistant for Dhirubhai Ambani University (DAU). "
        "I am here to help you navigate university life, policies, academics, and admissions. "
        "How can I help you today?"
    ),
    "farewell": (
        "Goodbye! Feel free to come back anytime if you need help with DAU information or your schedule."
    ),
    "thanks": (
        "You're welcome! Let me know if there's anything else I can help you with at DAU."
    ),
    "compliment": (
        "Thank you! Glad I could help. Feel free to ask anytime about DAU academics, schedules, policies, or campus life."
    ),
    "acknowledgment": (
        "Got it! Let me know whenever you need help with DAU information or your schedule."
    ),
    "wellbeing": (
        "Hello! I'm doing well, thank you for asking. I am AURA, the official AI assistant for "
        "Dhirubhai Ambani University (DAU). How can I assist you today?"
    ),
    "greeting": (
        "Hello! I am AURA, the official AI assistant for Dhirubhai Ambani University (DAU). "
        "I can help you with questions about admissions, academics, faculty, courses, and campus life. "
        "How can I assist you today?"
    ),
}
_PLANNER_SMALLTALK_FALLBACK = (
    "Glad to help! Let me know if you have any questions about DAU academics, schedules, policies, or campus life."
)


def _matches_only_phrases(query: str, pattern: re.Pattern) -> bool:
    """True when stripping recognized phrases leaves only safe conversational filler."""
    q = re.sub(r"[^\w\s']", " ", (query or "").lower())
    tokens = q.split()
    if not tokens:
        return False
    remainder = pattern.sub(" ", q).split()
    if len(remainder) == len(tokens):
        return False
    return all(word in _GREETING_FILLER for word in remainder)


def is_greeting_or_meta(query):
    # Only treat as greeting/meta when nothing outside recognized phrases and
    # filler remains: "hi what is the fee" or "nice hostel?" stay real questions.
    return _matches_only_phrases(query, _GREETING_RE)


def is_acknowledgment(query: str) -> bool:
    """True for standalone acknowledgments such as 'ok', 'got it', or 'cool'."""
    return _matches_only_phrases(query, _ACK_RE)


def classify_greeting_kind(query: str) -> str | None:
    """Classify a conversational/meta turn by its longest matching phrase."""
    q = re.sub(r"[^\w\s']", " ", (query or "").lower())
    best: tuple[int, int, str] | None = None
    for priority, (kind, pattern) in enumerate(_CATEGORY_RES):
        for m in pattern.finditer(q):
            cand = (m.end() - m.start(), -priority, kind)
            if best is None or cand > best:
                best = cand
    return best[2] if best is not None else None


def greeting_result(query: str, *, from_planner: bool = False, has_history: bool = False) -> dict:
    """Build a static, source-free response for greeting, praise, or meta turns."""
    kind = classify_greeting_kind(query)
    if kind is not None:
        answer = _GREETING_RESPONSES[kind]
    elif from_planner and has_history:
        answer = _PLANNER_SMALLTALK_FALLBACK
    else:
        answer = _GREETING_RESPONSES["greeting"]
    return {
        "answer": answer,
        "sources": [],
        "is_personal_data": False,
        "is_guardrail": True,
    }
