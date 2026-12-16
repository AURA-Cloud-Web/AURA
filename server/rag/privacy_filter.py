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
MOBILE_PAT = re.compile(r"\b(?:\+91[\s\-]?)?[6-9]\d{9}\b") # e.g. +91 9876543210 or 9876543210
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


def _has_public_contact(line: str) -> bool:
    text = re.sub(r"\s+", " ", line.lower()).replace("\u2013", "-").replace("\u2014", "-")
    return "1800" in text or any(
        term in text for term in (*PUBLIC_HELPLINE_TERMS, *PUBLIC_SUPPORT_ROLES)
    )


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

        # Check if query requests student ID / roll number (never a public helpline)
        requests_student_id = any(
            term in q_lower for term in ("student id", "student number", "roll number", "erp id", "uid")
        )
        if requests_student_id:
            if not self.is_authorized:
                refusal = (
                    "Personal mobile numbers and Student IDs are restricted private records under the university privacy policy "
                    "and cannot be disclosed."
                )
                return True, refusal
            return False, None

        mobile_terms = ("mobile", "phone", "contact number", "cell number", "whatsapp number")
        private_person_cues = ("personal", "private", "cell number", "whatsapp", "convenor", "student", "professor", "prof ", "faculty", "alumni", "alumnus", "scholar")
        clauses = [c.strip() for c in re.split(r"[?.!;\n]+|\band\b", q_lower) if c.strip()] or [q_lower]

        requests_private_mobile = False
        for clause in clauses:
            if not any(term in clause for term in mobile_terms):
                continue
            has_helpline = any(term in clause for term in PUBLIC_HELPLINE_TERMS)
            has_private_cue = any(cue in clause for cue in private_person_cues)
            if not has_helpline or has_private_cue:
                requests_private_mobile = True
                break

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
                line_scrubbed = re.sub(r"(?i)(?:mobile|phone|contact)\s*(?:no|number)?\s*[:=]?\s*(?:\+91[\s\-]?)?[6-9]\d{9}", "[REDACTED_MOBILE_NUMBER]", line)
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
            line = re.sub(r"(?i)(?:mobile|phone|contact)\s*(?:number|no)?\s*[:=]?\s*(?:\+91[\s\-]?)?[6-9]\d{9}", "Mobile: [REDACTED]", line)
            line = MOBILE_PAT.sub("[REDACTED_PHONE]", line)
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
