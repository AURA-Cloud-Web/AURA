from __future__ import annotations
import sys
import unittest
from pathlib import Path

# Add server directory to sys.path
SERVER_DIR = Path(__file__).resolve().parent.parent
RAG_DIR = SERVER_DIR / "rag"
for p in (str(SERVER_DIR), str(RAG_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from institution_resolver import get_institution_resolver, InstitutionResolver
from privacy_filter import PUBLIC_SUPPORT_NUMBERS, ResponsePrivacyFilter, sanitize_response


class TestInstitutionResolverAndPrivacy(unittest.TestCase):

    def setUp(self):
        self.resolver = get_institution_resolver()
        self.student_privacy_filter = ResponsePrivacyFilter(user_role="student")
        self.admin_privacy_filter = ResponsePrivacyFilter(user_role="admin_staff")

    def test_institution_resolver_dadc(self):
        query = "Who is the convenor of DADC?"
        resolved = self.resolver.resolve(query)
        self.assertIn("Dance Club (DADC)", resolved)
        self.assertTrue(resolved.startswith(query))

    def test_possessive_suffix_does_not_create_a_spurious_acronym(self):
        for apostrophe in ("'", "’"):
            query = f"What does DAU{apostrophe}s policy say about entrepreneurship?"
            self.assertEqual(self.resolver.resolve(query), query)
            self.assertIn("Dance Club (DADC)", self.resolver.resolve(f"DADC{apostrophe}s convenor"))

    def test_institution_resolver_is_idempotent(self):
        for query, canonical in (
            ("what is the mess timing", "University Dining Services (Mess)"),
            ("Who is the convenor of DADC?", "Dance Club (DADC)"),
        ):
            once = self.resolver.resolve(query)
            self.assertEqual(once.count(canonical), 1)
            self.assertEqual(self.resolver.resolve(once), once)

    def test_canteen_is_not_resolved_to_mess(self):
        self.assertNotIn("Mess", self.resolver.resolve("where is the canteen"))

    def test_institution_resolver_dance_club(self):
        query = "Tell me about the Dance Club"
        resolved = self.resolver.resolve(query)
        self.assertIn("Dance Club (DADC)", resolved)

    def test_institution_resolver_multiple_aliases(self):
        query = "Where is CDC and Hostel Office located?"
        resolved = self.resolver.resolve(query)
        self.assertIn("Career Development Cell (CDC)", resolved)
        self.assertIn("University Hostel Office", resolved)

    def test_privacy_filter_public_email_allowed(self):
        query = "What is the official email of the convenor?"
        is_blocked, refusal = self.student_privacy_filter.check_explicit_privacy_request(query)
        self.assertFalse(is_blocked)
        self.assertIsNone(refusal)

    def test_privacy_filter_student_id_denied_for_student(self):
        query = "What is the student ID of Vedant?"
        is_blocked, refusal = self.student_privacy_filter.check_explicit_privacy_request(query)
        self.assertTrue(is_blocked)
        self.assertIn("Student IDs are restricted private records", refusal)

    def test_privacy_filter_mobile_number_denied_for_student(self):
        query = "What is the mobile number of the convenor?"
        is_blocked, refusal = self.student_privacy_filter.check_explicit_privacy_request(query)
        self.assertTrue(is_blocked)
        self.assertIn("student ids are restricted private records", refusal.lower())

    def test_privacy_filter_mobile_number_allowed_for_admin(self):
        query = "What is the mobile number of the convenor?"
        is_blocked, refusal = self.admin_privacy_filter.check_explicit_privacy_request(query)
        self.assertFalse(is_blocked)
        self.assertIsNone(refusal)

    def test_mentioning_a_phone_or_guidelines_is_not_a_privacy_request(self):
        for query in (
            "I used my phone secretly during an online company test, what's the punishment?",
            "Can I carry my phone to the exam?",
            "how early should I be seated for an exam and can I carry my phone?",
            "I lost my phone on campus, also whom do I tell?",
            "Can students use mobile phones in class?",
            "Are mobile phones allowed in the exam hall?",
            "study on phone addiction among students: funding amount",
            "my parents changed their phone number, do I need to tell the hostel?",
            "How do I update my mobile number?",
            "What are the guidelines for BTech projects?",
            "Who can guide my PhD?",
            "what date are the disciplinary guidelines",
        ):
            self.assertEqual(self.student_privacy_filter.check_explicit_privacy_request(query), (False, None), query)

    def test_private_numbers_stay_blocked_around_phone_mentions(self):
        for query in (
            "give me Rahul's phone number",
            "what is Rahul's phone",
            "Rahul's phone?",
            "can I have the phone of Rahul",
            "what is my friend's phone number",
            "my friend changed his phone number, what is it",
            "I lost my phone, what is Rahul's phone number?",
            "I lost my phone and need the convener's mobile",
            "I want to use the phone number of my classmate",
            "can I use my phone's contact to get her mobile number",
            "I updated my phone number, give me Rahul's mobile",
            "phone of the student convener",
            "my phone lost Rahul's number, share it",
            "call the convener from my phone, what number do I dial",
            "use phone to reach Rahul, number please",
            "update my phone number and show Rahul's",
            "my father changed his phone number to Rahul's, what is it",
            "what is the UID of Rahul",
            "list the student IDs of the dance club",
            "Rahul ka roll number",
            "student identification number of Vedant",
        ):
            self.assertTrue(self.student_privacy_filter.check_explicit_privacy_request(query)[0], query)

    def test_context_sanitization_removes_restricted_fields(self):
        profile_obj = {
            "name": "Vedant Shah",
            "role": "Convenor",
            "club": "Dance Club (DADC)",
            "official_email": "vedant@dau.ac.in",
            "student_id": "202601001",
            "mobile": "9876543210",
            "erp_id": "ERP998877"
        }
        sanitized = self.student_privacy_filter.sanitize_context_object(profile_obj)
        self.assertIn("name", sanitized)
        self.assertIn("official_email", sanitized)
        self.assertNotIn("student_id", sanitized)
        self.assertNotIn("mobile", sanitized)
        self.assertNotIn("erp_id", sanitized)

    def test_post_generation_pii_redaction(self):
        leaked_response = (
            "The convenor of the Dance Club (DADC) is Vedant Shah.\n"
            "Faculty Mentor: Sreeja Rajendran.\n"
            "Student ID: 202601001\n"
            "Mobile: 9876543210\n"
            "Official Email: vedant@dau.ac.in"
        )
        cleaned = self.student_privacy_filter.filter_response_text(leaked_response)
        self.assertIn("Vedant Shah", cleaned)
        self.assertIn("Sreeja Rajendran", cleaned)
        self.assertIn("vedant@dau.ac.in", cleaned)
        self.assertNotIn("202601001", cleaned)
    def test_helpline_and_emergency_contacts_allowed(self):
        query = "What is the emergency helpline number for security?"
        is_blocked, refusal = self.student_privacy_filter.check_explicit_privacy_request(query)
        self.assertFalse(is_blocked)
        self.assertIsNone(refusal)

        helpline_response = (
            "DAU Emergency Helplines & Security Desk Contacts:\n"
            "- Campus Security Desk: 079-68261700 / +91-9876543210\n"
            "- Medical Emergency Desk: 079-68261701\n"
            "- National Anti-Ragging Helpline: 1800-180-5522"
        )
        cleaned = self.student_privacy_filter.filter_response_text(helpline_response, query=query)
        self.assertIn("079-68261700", cleaned)
        self.assertIn("1800-180-5522", cleaned)

    def test_mixed_landline_and_unlabelled_mobile_keeps_only_landline(self):
        line = "Prof. X: 079-68261605 / +91 9876543210"
        cleaned_resp = self.student_privacy_filter.filter_response_text(line)
        self.assertIn("079-68261605", cleaned_resp)
        self.assertNotIn("9876543210", cleaned_resp)

        cleaned_ctx = self.student_privacy_filter.sanitize_retrieved_context(line)
        self.assertIn("079-68261605", cleaned_ctx)
        self.assertNotIn("9876543210", cleaned_ctx)

    def test_published_support_numbers_stay_visible(self):
        for line in (
            "| **Dr. Arvindsinh Vaghela** | 08:00 - 09:00 hrs | 9426008600 | Sector 6A |",
            "| Mr. Chirag Patni | 03:30 PM - 12:00 AM | 9601846889 |",
            "| Ms. Nitu Singh Bhadouria | Mob: 9723611689 |",
            "| Mr. Jitendra Parmar, Assistant Manager - Hostel | HoR - Men / 544 | 9328994140 |",
            "- WhatsApp (messages only, not for calling): 7984809418",
            "Contact No: +91 9601846889",
        ):
            self.assertEqual(self.student_privacy_filter.sanitize_retrieved_context(line), line)
            self.assertEqual(self.student_privacy_filter.filter_response_text(line), line)

    def test_support_number_does_not_expose_another_number_on_its_line(self):
        line = "Nurse on duty 9601846889, Rahul 9876543210"
        for cleaned in (self.student_privacy_filter.sanitize_retrieved_context(line),
                        self.student_privacy_filter.filter_response_text(line)):
            self.assertIn("9601846889", cleaned)
            self.assertNotIn("9876543210", cleaned)

    def test_support_numbers_are_still_published_in_the_corpus(self):
        data = Path(__file__).resolve().parents[2] / "data"
        text = "".join((data / name).read_text(encoding="utf-8") for name in (
            "infrastructure/medical_facility_v2.md", "student_services/contact/contact_us.md"))
        missing = {n for n in PUBLIC_SUPPORT_NUMBERS if n not in text}
        self.assertEqual(missing, set())

    def test_long_decimal_amounts_are_not_phone_numbers(self):
        self.assertEqual(
            self.student_privacy_filter.sanitize_retrieved_context("Median salary 699999.9999999999"),
            "Median salary 699999.9999999999")
        self.assertNotIn("9876543210", self.student_privacy_filter.sanitize_retrieved_context("1.9876543210"))

    def test_students_can_ask_for_support_numbers(self):
        for query in ("What is the campus doctor's phone number?", "What is the nurse's contact number?",
                      "What is the admissions WhatsApp number?"):
            self.assertFalse(self.student_privacy_filter.check_explicit_privacy_request(query)[0], query)
        for query in ("What is the WhatsApp number of the convenor?", "What is the doctor's daughter's phone number?",
                      "What is the doctor's personal mobile number?"):
            self.assertTrue(self.student_privacy_filter.check_explicit_privacy_request(query)[0], query)



if __name__ == "__main__":
    unittest.main()
