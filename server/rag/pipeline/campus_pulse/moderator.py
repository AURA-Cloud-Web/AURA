"""Deterministic acceptance checks for anonymous student submissions."""
import re
import unicodedata


COMMAND = re.compile(r"\s*(confirm|post|publish|yes|submit review|cancel|discard)[.!]?\s*", re.I)
WRITE = re.compile(
    r"^(?:please )?(?:post|submit|share|log|report|review|rate)\b|\b[1-5]\s*/\s*5\b|"
    r"\b(?:i found|i tried|in my experience|my experience|i recommend|i rated)\b|"
    r"\b(?:broken|fixed|restored|resolved|dead|outage|not working|same issue|for me too)\b|"
    r"\b(?:grading|workload|labs?|exams?|attendance|food|dosa)\b.{0,28}"
    r"\b(?:easy|hard|fair|unfair|strict|moderate|heavy|light|chill|crispy|great|poor)\b", re.I)
SUBJECT = re.compile(r"\b(?:[a-z]{2,4}\s?\d{3,4}|reviews?|grading|workload|labs?|exams?|attendance|food|canteen|mess|dosa|hostel|hall|wing|water cooler|wifi|wi-fi|campus tip|report an? issue)\b", re.I)
DISHES = ("masala dosa", "plain dosa", "dosa", "idli", "samosa", "pav bhaji", "thali", "sandwich",
          "paratha", "biryani", "noodles", "pizza", "poha", "uttapam", "dal", "ice cream")
QUESTION = re.compile(r"^(?:can|could|would|should|do|does|did|is|are|was|were|what|which|who|how|why|where|when|tell me|show me)\b", re.I)
BLOCK = re.compile(
    r"\b(?:fuck\w*|shit\w*|bitch\w*|asshole|bastard|idiot|moron|retard\w*|nigg\w*|fagg\w*|chutiya|madarchod)\b|"
    r"\b(?:prof(?:essor)?|teacher|instructor|lecturer|he|she)(?:\s+\w+){0,5}\s+"
    r"(?:useless|incompetent|worthless|stupid|disgusting)\b|"
    r"\b(?:useless|incompetent|worthless|stupid)\s+(?:prof(?:essor)?|teacher|instructor|lecturer)\b|"
    r"\b(?:kill|hurt|attack)\s+(?:him|her|them|the (?:professor|teacher))\b|"
    r"\b(?:roll|student\s*id|erp\s*id)\s*(?:no\.?|number|#|:)?\s*\d+|"
    r"[^\s@]+@[^\s@]+|(?:\+?\d[\s().-]*){8,}|https?://|www\.", re.I)
ISSUES = {"wifi", "water", "electricity", "hygiene", "washing_machine", "other"}


def command(text):
    match = COMMAND.fullmatch(text)
    return match[1].lower() if match else None


_ABUSE_SIGNAL = re.compile(
    r"\b(?:fuck(?:ing|ed|er)?|shit(?:ty)?|bitch|asshole|bastard|dick|cunt|slut|whore|"
    r"chutiya|madarchod|bhenchod|harami|kamina|gandu|randi)\b|"
    r"\b(?:useless|incompetent|worthless|stupid)\s+(?:prof(?:essor)?|teacher|instructor|lecturer)\b|"
    r"\b(?:kill|hurt|attack)\s+(?:him|her|them|the (?:professor|teacher))\b",
    re.I,
)


def write_signal(text):
    text = text.strip()
    return bool(SUBJECT.search(text) and (WRITE.search(text) or _ABUSE_SIGNAL.search(text))
                and "?" not in text and not QUESTION.search(text)
                and not re.search(r"\b(?:do not|don't|never) (?:post|submit|publish|report)\b", text, re.I))


def safe(text):
    if not isinstance(text, str):
        return False
    normalized = unicodedata.normalize("NFKC", text)
    return not BLOCK.search("".join(c for c in normalized if unicodedata.category(c) != "Cf"))


def hostel_action(text):
    """Never let extraction turn a report of a fault into a resolution vote."""
    fixed = re.search(r"\b(fixed|restored|resolved|repaired|working again|back up)\b", text, re.I)
    negated = re.search(r"\b(?:not|never|isn.t|wasn.t|almost|partially)\s+(?:yet\s+)?(?:fixed|restored|resolved|repaired|working|back)", text, re.I)
    if fixed and not negated:
        if re.search(r"\b(?:still broken|broken again|still down|still not working)\b", text, re.I):
            return None
        return "resolve_issue"
    if re.search(r"\b(?:same issue|for me too|also affected|confirm (?:the |this )?issue)\b", text, re.I):
        return "confirm_issue"
    return "new_issue"


def validate(raw, category, query):
    if not isinstance(raw, dict) or raw.get("missing_required_info"):
        raise ValueError("Please include the subject and the details you want to share.")
    body = raw.get("clean_summary")
    if not isinstance(body, str) or not 10 <= len(body.strip()) <= (500 if category == "hostel" else 1200) or not safe(body):
        raise ValueError("Please rephrase the feedback without personal details or insults.")
    data = {"body": body.strip()}
    if category == "hostel":
        issue = raw.get("issue_type")
        if issue not in ISSUES:
            raise ValueError("Which facility is affected?")
        location = raw.get("location_detail") or ""
        if not isinstance(location, str) or len(location) > 128 or not safe(location):
            raise ValueError("Please describe the wing or floor without personal details.")
        return {**data, "issue_type": issue, "location": location.strip()}
    rating = raw.get("overall_rating")
    if type(rating) is not int or not 1 <= rating <= 5:
        raise ValueError("What rating from 1 to 5 would you give it?")
    metrics = raw.get("metrics") or {}
    if not isinstance(metrics, dict):
        raise ValueError("Please restate the course feedback.")
    accepted = {}
    for key, value in metrics.items():
        if category == "course" and key in {"workload", "grading", "exam_difficulty"} and type(value) is int and 1 <= value <= 5:
            accepted[key] = value
        if category == "course" and key == "attendance_strict" and type(value) is bool:
            accepted[key] = value
    if category == "food":
        for dish in DISHES:
            if re.search(r"\b" + dish + r"\b", query, re.I):
                accepted["dish"] = dish
                break
    return {**data, "rating": rating, "metrics": accepted}
