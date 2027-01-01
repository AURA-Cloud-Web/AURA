from __future__ import annotations
import re
import json
from typing import Dict, List, Set, Any, Optional, Tuple, Union

# Public fields allowed by default under Principle of Least Disclosure
PUBLIC_FIELDS: Set[str] = {
    "name",
    "position",
    "role",
    "club",
    "committee",
    "department",
    "faculty_mentor",
    "official_email",
    "email",
    "email_id",
    "contact_email",
    "personal_email",
    "office_location",
    "office_room",
    "office_timings",
    "public_responsibilities",
    "designation",
    "academic_year",
    "programme",
    "branch"
}

# Restricted sensitive fields that MUST NOT be disclosed by default
RESTRICTED_FIELDS: Set[str] = {
    "student_id",
    "student_number",
    "roll_number",
    "mobile",
    "mobile_number",
    "phone",
    "phone_number",
    "contact_number",
    "erp_id",
    "uid",
    "auth_id",
    "internal_id",
    "personal_address",
    "address",
    "dob",
    "date_of_birth",
    "emergency_contact",
    "aadhaar_number",
    "pan_number"
}

# Roles authorized to view restricted administrative fields
AUTHORIZED_ROLES: Set[str] = {
    "admin_staff",
    "superadmin",
    "dean_students",
    "dean_academic",
    "registrar"
}

# Keywords for public institutional helplines and emergency services
PUBLIC_HELPLINE_TERMS: Set[str] = {
    "helpline", "emergency", "security", "reception", "desk", "hospital",
    "ambulance", "toll free", "1800", "landline", "office number",
    "medical emergency", "police", "fire", "anti-ragging", "counseling"
}

# Regex patterns for scanning PII leaks in raw text
STUDENT_ID_PAT = re.compile(r"\b20\d{7}\b", re.IGNORECASE) # e.g. 202401001
# Digits after an amount's decimal point (499999.9999999999) are not a phone number.
# Match grouped numbers too. The replacement function distinguishes monetary ranges.
MOBILE_PAT = re.compile(
    r"(?<!\d{3}\.)(?<!\w)(?:\+91[ \-]?)?(?:[6-9]\d{9}|[6-9]\d{4}[ -]\d{5}"
    r"|[6-9]\d{2}[ -]\d{3}[ -]\d{4}|[6-9]\d{3}[ -]\d{3}[ -]\d{3})\b"
)
UUID_PAT = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")

# Official support roles whose published contact numbers students may need
# in an emergency (hostel wardens, hostel supervisors, counsellor, placement).
PUBLIC_SUPPORT_ROLES = (
    "warden",
    "hostel supervisor",
    "counsellor",
    "counselor",
    "counselling",
    "assistant manager - placement",
)

# Numbers the university publishes for students to call: the campus medical
# centre, hostel managers, the counsellor and the admissions WhatsApp line.
# These stay visible even when the line around them names no support role.
PUBLIC_SUPPORT_NUMBERS = frozenset({
    "9426608600", "9427600923", "9429459829",  # visiting doctors
    "9601846889",  # nurse
    "9723611689",  # counsellor
    "9328994140", "9328994142",  # hostel managers
    "7984809418",  # admissions WhatsApp
})


def _hide_mobile(replacement: str):
    def replace(match: re.Match) -> str:
        # Round groups alone are not evidence of a fee. They may be a phone number.
        if re.fullmatch(r"\d{3}[05]0[ -]\d{3}[05]0", match.group(0)):
            before = match.string[:match.start()]
            if re.search(r"(?:\b(?:fees?|stipend|salary|amount|cost|inr|rs\.?)|₹)(?:\s+(?:is|of))?[:\s]*$", before, re.I):
                return match.group(0)
        number = re.sub(r"\D", "", match.group(0))[-10:]
        return match.group(0) if number in PUBLIC_SUPPORT_NUMBERS else replacement
    return replace


# Whole words, so that "Cybersecurity" and "firewall" don't count as security and fire.
_PUBLIC_CONTACT = re.compile(
    r"\b(?:" + "|".join(re.escape(term) for term in sorted({*PUBLIC_HELPLINE_TERMS, *PUBLIC_SUPPORT_ROLES})) + r")s?\b"
)


def _has_public_contact(line: str) -> bool:
    text = re.sub(r"\s+", " ", line.lower()).replace("\u2013", "-").replace("\u2014", "-")
    return bool(re.search(r"\b1800", text) or _PUBLIC_CONTACT.search(text))


_MOBILE = (
    r"mobile(?!\s+(?:app|comput|develop|communicat))"
    r"|mob\s*(?:no|number)s?"
    r"|cell\s*(?:phone|number|no)s?"
    r"|whats\s?app"
)
_INDIC_PRIVATE_PHONE = r"मोबाइल|व्हाट्सएप"
_INDIC_PHONE = rf"फोन|फ़ोन|संपर्क\s*नंबर|{_INDIC_PRIVATE_PHONE}"
_OFFICE_UNIT = re.compile(
    r"\b(?:placement|development|redressal|grievance|research|innovation|women'?s?)\s+cell\b"
    r"|\bstudents?\s+(?:counsell?or|affairs|services|section)\b"
    r"|\bdean\s*\(?\s*(?:of\s+)?students?\b"
    r"|\bhalls?\s+of\s+residence\b"
    r"|\badmissions?\s+(?:office\s+)?whats\s?app\b", re.I)
_PRIVATE_NUMBER = re.compile(
    rf"\b(?:personal|private|home|residence|residential|{_MOBILE})\b|{_INDIC_PRIVATE_PHONE}", re.I)
_PHONE = re.compile(
    rf"\b(?:phones?(?!\s+(?:ban|policy|rules?|allowed|prohibited|usage|use|charging|charger|booth))"
    rf"|ph\s*(?:no|number)s?"
    rf"|(?:personal|private)\s+(?:no|number)s?"
    rf"|telephone|contact\s+(?:no|number)s?|extension\s+(?:no|number)s?"
    rf"|extension"
    rf"|(?:her|his|their|your)\s+digits|{_MOBILE})\b|{_INDIC_PHONE}", re.I)
_PRIVATE_PERSON = re.compile(
    r"\b(?:students?|conven[eo]rs?|classmates?|friends?|roommates?|alumn(?:i|us|a)|scholars?"
    r"|sons?|daughters?|wife|husband|spouse|brothers?|sisters?|mother|father|parents?|family|relatives?)\b", re.I)
_PUBLIC_OWNER = re.compile(
    r"\b(?:prof|professor|dr|faculty|dean|registrar|office|official|department|campus"
    r"|warden|supervisor|counsell?or|library|doctors?|nurses?)\b", re.I)
_LOCATION = re.compile(
    r"\b(?:from|in|at|on)\s+(?:the\s+)?(?:\w+\s+)?(?:department|campus|office)\b"
    r"|\(\s*(?:office|department|campus)\s*\)"
    r"|\bfor\s+(?:the\s+|a\s+)?(?:\w+\s+){0,2}drill\b", re.I)
_ABBREV = re.compile(r"\b(prof|dr|mr|mrs|ms|no|ph|mob|[a-z])\.", re.I)
_PRONOUN = re.compile(r"\b(?:his|her|their|him|them)\b", re.I)
_SPACED_PHONE_WORDS = re.compile(
    r"\b(?:p\s+h\s+o\s+n\s+e|m\s+o\s+b\s+i\s+l\s+e|c\s+e\s+l\s+l|w\s+h\s+a\s+t\s+s\s*a\s+p\s+p)\b", re.I)
# Whole words only: "guide" and "guidelines" contain "uid".
_PRIVATE_ID = re.compile(
    r"\b(?:student\s+(?:id(?:s|entity|entification)?|numbers?)|roll\s+numbers?|erp\s+ids?|uids?)\b", re.I)
# Questions about these numbers in general, or about one's own card. Each part of
# a question that names such a number has to be one of these.
_ID = r"(?:student\s+(?:id(?:s|entity|entification)?|numbers?)|roll\s+numbers?|erp\s+ids?|uids?)"
_ID_IN_GENERAL = re.compile(
    rf"\b{_ID}\s*(?:cards?|formats?|patterns?|structure|means?|system)\b"
    rf"|\b(?:formats?|patterns?|structure|meaning)\s+of\s+(?:an?\s+|the\s+|our\s+|my\s+)?{_ID}\b"
    rf"|\b(?:carry|bring|write|writing|enter|mention|fill(?:\s+in)?|lost|lose|forgot|forget|misplaced|duplicate|replace)\s+"
    rf"(?:my\s+|the\s+|an?\s+|our\s+)?(?:new\s+)?{_ID}\b"
    rf"|^\s*(?:is|are|do|does|should|must|will|when|where|why)\b.{{0,60}}\b{_ID}\b.{{0,60}}"
    rf"\b(?:needed|need|required|necessary|mandatory|compulsory|issued|allott?ed|assigned|generated)\b", re.I)
_SOMEONE_ELSE = re.compile(
    rf"(?<!what)(?<!it)(?<!that)(?<!where)(?<!today)['’]s\b|\b(?:his|her|him|their|them|someone|somebody|k[aei])\b"
    rf"|\b(?:friend|classmate|roommate|batchmate|brother|sister)s?\b|\b{_ID}\s+(?:cards?\s+)?(?:of|belonging)\b", re.I)
# "An extension for my assignment" asks for more time, not for an office extension.
_MORE_TIME = re.compile(
    r"\ban\s+extension\b|\b(?:thesis|dissertation|deadline|submission|assignment|project|report|lab|fees?|payment|registration"
    r"|stay|hostel|leave|visa|scholarship|loan|semester|course|internship|exam|due|date|days?|weeks?)\b", re.I)
_OFFICE_EXTENSION = re.compile(
    r"\b(?:numbers?|nos?|dial|call|phones?|telephone|intercom|landline|desk|offices?|reach)\b|['’]s\s+(?:\w+\s+)?extension\b", re.I)
_NOT_A_NUMBER = r"(?!\s*(?:no|nos|num|numbers?|contacts?|digits|details?|of|for)\b)"
_DEVICE = r"(?:(?:mobile|cell|smart)\s*)?phones?"
# A phone as an object, not a request for someone's number: "my phone",
# "carry a phone", "are mobile phones allowed". Only the speaker's own phone or
# a use of one counts, so "Rahul's phone" and "the phone of Rahul" do not.
_PHONE_AS_DEVICE = re.compile(
    rf"\bmy\s+(?:own\s+)?(?:{_DEVICE}|mobile){_NOT_A_NUMBER}(?!['’])\b"
    rf"|\b(?:us(?:e|es|ed|ing)|carry(?:ing)?|carried|bring(?:ing)?|brought|charg(?:e|ing))\s+"
    rf"(?:(?:a|the|their|our|any)\s+)?{_DEVICE}{_NOT_A_NUMBER}(?!['’])\b"
    rf"|\b{_DEVICE}\s+(?:addiction|usage|use|ban|allowed|permitted|prohibited|banned)\b"
    # Having a phone somewhere: "have a mobile phone in the exam", "keep phones in the lab".
    rf"|\b(?:ha(?:ve|ving|s)|keep(?:ing)?|kept|tak(?:e|ing)|possess(?:ing|ion\s+of)?)\s+(?:(?:a|an|any|the|our|their|my|switched[\s-]off)\s+){{0,3}}"
    rf"(?:{_DEVICE}|mobiles?)(?:\s+with\s+(?:me|us|them))?\s+(?:inside|in|into|during|at|to|while)\s+(?:(?:a|an|any|the|my|our)\s+)?"
    rf"(?:\w+\s+)?(?:exam(?:ination)?s?|tests?|quiz(?:zes)?|viva|class(?:es|rooms?)?|labs?|lectures?|library|halls?)\b"
    rf"|\bfor\s+(?:having|keeping|possessing)\s+(?:an?\s+)?{_DEVICE}{_NOT_A_NUMBER}(?!['’])\b"
    # The planner's search wording is checked too: "mobile phones in examination hall rule".
    rf"|\b{_DEVICE}\s+(?:in|inside|during)\s+(?:(?:a|an|the)\s+)?(?:exam(?:ination)?s?|tests?|class(?:es|rooms?)?|labs?|library)\b"
    rf"|\bpossession\s+of\s+(?:an?\s+)?{_DEVICE}{_NOT_A_NUMBER}(?!['’])\b"
    # The network, not a number.
    r"|\bmobile\s+(?:network|coverage|signals?|data|towers?|recharge|reception)\b"
    rf"|\b(?:a|my)\s+(?:lost|stolen|missing|misplaced)\s+(?:{_DEVICE}|mobile){_NOT_A_NUMBER}(?!['’])"
    rf"|\b{_DEVICE}\s+(?:are\s+|is\s+)?(?:allowed|permitted|prohibited|banned)\b"
    rf"|\b(?:are|is)\s+(?:a\s+|the\s+)?(?:{_DEVICE}|mobiles?)\s+(?:allowed|permitted|prohibited|banned)\b"
    # "exam me phone mil gaya": a phone was found during an exam.
    rf"|\b(?:exam|viva|midsem|endsem)\s+(?:me|mein|mai)\s+{_DEVICE}\s+(?:mil\s+(?:gaya|jaye)|pakda|allowed)\b"
    # Telling us that a number changed is not asking for it.
    rf"|\b(?:chang(?:e|ed|ing)|updat(?:e|ed|ing))\s+my\s+(?:{_DEVICE}|mobile|contact)\s+(?:no|numbers?)\b"
    rf"|\bmy\s+(?:parents?|father|mother|guardians?)\s+(?:have\s+|has\s+)?chang(?:e|ed)\s+(?:their|his|her)\s+"
    rf"(?:{_DEVICE}|mobile|contact)\s+(?:no|numbers?)\b", re.I)
# "My phone lost Rahul's number" and "update my number and show Rahul's" still ask
# for a number, so the device reading does not apply to the question.
_STILL_ASKS_NUMBER = re.compile(r"\b(?:numbers?|digits|dial)\b|['’]s\s*(?:$|[?.!,;]|\band\b)", re.I)
_LEET_MAP = str.maketrans("01345", "oieas")
_LEET_CHAR = re.compile(r"(?<=[a-z])[01345](?=[a-z])", re.I)


def _normalize_privacy_query(q_lower: str) -> str:
    text = _ABBREV.sub(r"\1", q_lower)
    text = _SPACED_PHONE_WORDS.sub(lambda m: re.sub(r"\s+", "", m.group(0)), text)
    text = _LEET_CHAR.sub(lambda m: m.group(0).translate(_LEET_MAP), text)
    return text


def _split_privacy_clauses(q_lower: str) -> List[str]:
    norm = _normalize_privacy_query(q_lower)
    without_devices = _PHONE_AS_DEVICE.sub(" device ", norm)
    if not _STILL_ASKS_NUMBER.search(without_devices):
        norm = without_devices
    raw_clauses = [c.strip() for c in re.split(r"[?.!;\n:]+|\band\b", norm) if c.strip()]
    clauses: List[str] = []
    for raw in raw_clauses:
        parts = [p.strip() for p in re.split(r",\s*also\b", raw) if p.strip()]
        if len(parts) > 1 and _PHONE.search(parts[0]):
            clauses.append(parts[0])
            for extra in parts[1:]:
                clauses.append(extra if _PHONE.search(extra) else f"phone {extra}")
        else:
            clauses.extend(parts)
    return [
        clause.replace("extension", "more time")
        if _MORE_TIME.search(clause) and not _OFFICE_EXTENSION.search(clause) else clause
        for clause in clauses
    ]


def _asks_private_id(q_lower: str) -> bool:
    if not _PRIVATE_ID.search(q_lower):
        return False
    if _SOMEONE_ELSE.search(q_lower):
        return True
    clauses = re.split(r"[?.!;,\n]+|\band\b", _ABBREV.sub(r"\1", q_lower))
    return any(_PRIVATE_ID.search(clause) and not _ID_IN_GENERAL.search(clause) for clause in clauses)


def _asks_private_number(clause):
    clause = _OFFICE_UNIT.sub("office", clause)
    clause = _LOCATION.sub(" ", clause)
    if not _PHONE.search(clause):
        return False
    if _PRIVATE_NUMBER.search(clause) or _PRIVATE_PERSON.search(clause):
        return True
    if any(term in clause for term in PUBLIC_HELPLINE_TERMS) or _PUBLIC_OWNER.search(clause):
        return False
    return True


def is_pronoun_phone_followup(query: str) -> bool:
    """True when a follow-up asks for a phone number using a 3rd-person pronoun
    without naming a private number type, private person, or student ID, so the
    planner can resolve the subject before the privacy check runs."""
    if not query:
        return False
    q_lower = query.lower()
    if _asks_private_id(q_lower):
        return False
    clauses = _split_privacy_clauses(q_lower)
    has_pronoun_phone = False
    for clause in clauses:
        cleaned = _LOCATION.sub(" ", _OFFICE_UNIT.sub("office", clause))
        if not _PHONE.search(cleaned):
            continue
        if _PRIVATE_NUMBER.search(cleaned) or _PRIVATE_PERSON.search(cleaned):
            return False
        if any(term in cleaned for term in PUBLIC_HELPLINE_TERMS) or _PUBLIC_OWNER.search(cleaned):
            continue
        if _PRONOUN.search(cleaned):
            has_pronoun_phone = True
        else:
            return False
    return has_pronoun_phone


class ResponsePrivacyFilter:
    """
    Response Privacy Filter & Attribute RBAC Engine.
    Enforces the Principle of Least Disclosure across retrieved context and LLM outputs.
    Protects private living entity PII (Student IDs, personal mobile numbers) while preserving
    public institutional helplines, emergency contacts, and desk landlines.
    """

    def __init__(self, user_role: str = "student"):
        self.user_role = user_role.lower() if user_role else "student"
        self.is_authorized = self.user_role in AUTHORIZED_ROLES

    def sanitize_context_object(self, obj: Any) -> Any:
        """
        Recursively strip/redact restricted fields from structured JSON/dict objects
        BEFORE passing context to the LLM prompt.
        """
        if not obj:
            return obj

        if isinstance(obj, dict):
            sanitized = {}
            for k, v in obj.items():
                key_lower = k.lower()
                if not self.is_authorized and key_lower in RESTRICTED_FIELDS:
                    continue  # Strip restricted field entirely
                sanitized[k] = self.sanitize_context_object(v)
            return sanitized

        elif isinstance(obj, list):
            return [self.sanitize_context_object(item) for item in obj]

        return obj

    def check_explicit_privacy_request(self, query: str) -> Tuple[bool, Optional[str]]:
        """
        Inspect if the user is explicitly requesting restricted sensitive fields of a living individual
        (e.g., 'What is the mobile number of the convenor?', 'What is the student ID?').
        
        Public helplines, security desks, and emergency contacts are explicitly EXEMPT and ALLOWED.
        """
        if not query:
            return False, None

        q_lower = query.lower()

        # Someone's student ID or roll number is never public. What the number looks
        # like, or how to replace a lost card, is an ordinary question.
        requests_student_id = _asks_private_id(q_lower)
        if requests_student_id:
            if not self.is_authorized:
                refusal = (
                    "Personal mobile numbers and Student IDs are restricted private records under the university privacy policy "
                    "and cannot be disclosed."
                )
                return True, refusal
            return False, None

        clauses = _split_privacy_clauses(q_lower)
        requests_private_mobile = any(_asks_private_number(c) for c in clauses)

        if requests_private_mobile:
            if not self.is_authorized:
                refusal = (
                    "Personal mobile numbers and Student IDs are restricted private records under the university privacy policy "
                    "and cannot be disclosed."
                )
                return True, refusal

        return False, None

    def sanitize_retrieved_context(self, context_text: str, own_erp_id: Optional[str] = None) -> str:
        """
        Filter raw text chunks retrieved from vector search to remove embedded personal PII
        (student IDs, personal mobile numbers) unless the user is authorized.
        Preserves public helplines, emergency contacts, and the requester's own ERP ID when specified.
        """
        if not context_text or self.is_authorized:
            return context_text

        own_id = str(own_erp_id).strip() if own_erp_id else ""

        def _scrub_ctx_id(m: re.Match) -> str:
            if own_id and m.group(1) == own_id:
                return m.group(0)
            return "[REDACTED_STUDENT_ID]"

        # Scrub 9-digit Student IDs when listed as private attributes (except requester's own ID)
        sanitized = re.sub(
            r"(?i)(?:student\s*id|roll\s*no|roll\s*number|erp\s*id)\s*[:=]?\s*(20\d{7})",
            _scrub_ctx_id,
            context_text,
        )
        
        # Scrub personal mobile numbers except lines naming a public helpline
        # or an official support role (warden, hostel supervisor, counsellor...).
        # Landlines (079-) are not mobiles, so they no longer exempt a line.
        lines = sanitized.splitlines()
        filtered_lines = []
        for line in lines:
            if _has_public_contact(line):
                filtered_lines.append(line)
            else:
                line_scrubbed = re.sub(r"(?i)(?:mobile|phone|contact)\s*(?:no|number)?\s*[:=]?\s*(?:\+91[\s\-]?)?[6-9]\d{9}", _hide_mobile("[REDACTED_MOBILE_NUMBER]"), line)
                line_scrubbed = MOBILE_PAT.sub(_hide_mobile("[REDACTED_MOBILE_NUMBER]"), line_scrubbed)
                filtered_lines.append(line_scrubbed)

        return "\n".join(filtered_lines)

    def filter_response_text(
        self,
        response_text: str,
        query: str = "",
        own_erp_id: Optional[str] = None,
    ) -> str:
        """
        Post-generation sanitizer: Scans final LLM response text to guarantee no leak
        of living entity PII (Student ID, Personal Mobile Number, UUIDs).
        Preserves public helplines and emergency desk numbers.

        The helpline exemption is scoped per LINE (matching
        sanitize_retrieved_context above), never to the whole response: a
        reply that happens to mention "the department office" or "security
        desk" anywhere must not exempt an UNRELATED private mobile number
        elsewhere in the same reply from redaction. The previous whole-text
        check did exactly that -- "any(term in q_lower or term in resp_lower
        ...)" treated one helpline-sounding word ANYWHERE in the question or
        the entire answer as license to skip mobile-number redaction for the
        ENTIRE answer, including sentences with no connection to that word.
        """
        if not response_text or self.is_authorized:
            return response_text

        sanitized = response_text

        # 1. Redact Student IDs if leaked in text, while exempting the
        #    requester's own ERP roll number on personal ERP turns.
        own_id = str(own_erp_id).strip() if own_erp_id else ""

        def _redact_labeled_id(m: re.Match) -> str:
            if own_id and m.group(1) == own_id:
                return m.group(0)
            return "Student ID: [REDACTED]"

        def _redact_bare_id(m: re.Match) -> str:
            if own_id and m.group(0) == own_id:
                return m.group(0)
            return "[REDACTED_ID]"

        sanitized = re.sub(
            r"(?i)(?:student\s*id|roll\s*number|roll\s*no|student\s*#)\s*[:=]?\s*(20\d{7})",
            _redact_labeled_id,
            sanitized,
        )
        sanitized = STUDENT_ID_PAT.sub(_redact_bare_id, sanitized)

        # 2. Redact personal Phone / Mobile numbers -- line by line, exempting
        #    only the line that actually mentions a public helpline term or an official support role.
        lines = sanitized.splitlines(keepends=True)
        redacted_lines = []
        for line in lines:
            if _has_public_contact(line):
                redacted_lines.append(line)
                continue
            line = re.sub(r"(?i)(?:mobile|phone|contact)\s*(?:number|no)?\s*[:=]?\s*(?:\+91[\s\-]?)?[6-9]\d{9}", _hide_mobile("Mobile: [REDACTED]"), line)
            line = MOBILE_PAT.sub(_hide_mobile("[REDACTED_PHONE]"), line)
            redacted_lines.append(line)
        sanitized = "".join(redacted_lines)

        # 3. Redact UUIDs (always)
        sanitized = UUID_PAT.sub("[REDACTED_UUID]", sanitized)

        return sanitized


def sanitize_response(
    response_text: str,
    user_role: str = "student",
    query: str = "",
    own_erp_id: Optional[str] = None,
) -> str:
    """Convenience helper to sanitize an LLM output string."""
    privacy_filter = ResponsePrivacyFilter(user_role=user_role)
    return privacy_filter.filter_response_text(response_text, query=query, own_erp_id=own_erp_id)
