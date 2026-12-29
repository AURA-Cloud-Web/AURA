from __future__ import annotations

from pathlib import Path

import pytest

from institution_resolver import get_institution_resolver
from privacy_filter import PUBLIC_SUPPORT_NUMBERS, ResponsePrivacyFilter


@pytest.fixture
def resolver():
    return get_institution_resolver()


@pytest.fixture
def student_filter():
    return ResponsePrivacyFilter(user_role="student")


@pytest.fixture
def admin_filter():
    return ResponsePrivacyFilter(user_role="admin_staff")


class TestInstitutionResolverAndPrivacy:
    def test_institution_resolver_dadc(self, resolver):
        query = "Who is the convenor of DADC?"
        resolved = resolver.resolve(query)
        assert "Dance Club (DADC)" in resolved
        assert resolved.startswith(query)

    @pytest.mark.parametrize("apostrophe", ["'", "’"])
    def test_possessive_suffix_does_not_create_a_spurious_acronym(self, resolver, apostrophe):
        query = f"What does DAU{apostrophe}s policy say about entrepreneurship?"
        assert resolver.resolve(query) == query
        assert "Dance Club (DADC)" in resolver.resolve(f"DADC{apostrophe}s convenor")

    @pytest.mark.parametrize(
        "query,canonical",
        [
            ("what is the mess timing", "University Dining Services (Mess)"),
            ("Who is the convenor of DADC?", "Dance Club (DADC)"),
        ],
    )
    def test_institution_resolver_is_idempotent(self, resolver, query, canonical):
        once = resolver.resolve(query)
        assert once.count(canonical) == 1
        assert resolver.resolve(once) == once

    def test_canteen_is_not_resolved_to_mess(self, resolver):
        assert "Mess" not in resolver.resolve("where is the canteen")

    def test_institution_resolver_dance_club(self, resolver):
        assert "Dance Club (DADC)" in resolver.resolve("Tell me about the Dance Club")

    def test_institution_resolver_multiple_aliases(self, resolver):
        resolved = resolver.resolve("Where is CDC and Hostel Office located?")
        assert "Career Development Cell (CDC)" in resolved
        assert "University Hostel Office" in resolved

    def test_privacy_filter_public_email_allowed(self, student_filter):
        assert student_filter.check_explicit_privacy_request("What is the official email of the convenor?") == (False, None)

    def test_privacy_filter_student_id_denied_for_student(self, student_filter):
        is_blocked, refusal = student_filter.check_explicit_privacy_request("What is the student ID of Vedant?")
        assert is_blocked
        assert "Student IDs are restricted private records" in refusal

    def test_privacy_filter_mobile_number_denied_for_student(self, student_filter):
        is_blocked, refusal = student_filter.check_explicit_privacy_request("What is the mobile number of the convenor?")
        assert is_blocked
        assert "student ids are restricted private records" in refusal.lower()

    def test_privacy_filter_mobile_number_allowed_for_admin(self, admin_filter):
        assert admin_filter.check_explicit_privacy_request("What is the mobile number of the convenor?") == (False, None)

    @pytest.mark.parametrize(
        "query",
        [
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
        ],
    )
    def test_mentioning_a_phone_or_guidelines_is_not_a_privacy_request(self, student_filter, query):
        assert student_filter.check_explicit_privacy_request(query) == (False, None)

    @pytest.mark.parametrize(
        "query",
        [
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
        ],
    )
    def test_private_numbers_stay_blocked_around_phone_mentions(self, student_filter, query):
        assert student_filter.check_explicit_privacy_request(query)[0]

    def test_context_sanitization_removes_restricted_fields(self, student_filter):
        profile_obj = {
            "name": "Vedant Shah",
            "role": "Convenor",
            "club": "Dance Club (DADC)",
            "official_email": "vedant@dau.ac.in",
            "student_id": "202601001",
            "mobile": "9876543210",
            "erp_id": "ERP998877",
        }
        sanitized = student_filter.sanitize_context_object(profile_obj)
        assert "name" in sanitized and "official_email" in sanitized
        for key in ("student_id", "mobile", "erp_id"):
            assert key not in sanitized

    def test_post_generation_pii_redaction(self, student_filter):
        leaked_response = (
            "The convenor of the Dance Club (DADC) is Vedant Shah.\n"
            "Faculty Mentor: Sreeja Rajendran.\n"
            "Student ID: 202601001\n"
            "Mobile: 9876543210\n"
            "Official Email: vedant@dau.ac.in"
        )
        cleaned = student_filter.filter_response_text(leaked_response)
        assert "Vedant Shah" in cleaned
        assert "Sreeja Rajendran" in cleaned
        assert "vedant@dau.ac.in" in cleaned
        assert "202601001" not in cleaned

    def test_helpline_and_emergency_contacts_allowed(self, student_filter):
        query = "What is the emergency helpline number for security?"
        assert student_filter.check_explicit_privacy_request(query) == (False, None)
        helpline_response = (
            "DAU Emergency Helplines & Security Desk Contacts:\n"
            "- Campus Security Desk: 079-68261700 / +91-9876543210\n"
            "- Medical Emergency Desk: 079-68261701\n"
            "- National Anti-Ragging Helpline: 1800-180-5522"
        )
        cleaned = student_filter.filter_response_text(helpline_response, query=query)
        assert "079-68261700" in cleaned
        assert "1800-180-5522" in cleaned

    def test_mixed_landline_and_unlabelled_mobile_keeps_only_landline(self, student_filter):
        line = "Prof. X: 079-68261605 / +91 9876543210"
        cleaned_resp = student_filter.filter_response_text(line)
        assert "079-68261605" in cleaned_resp and "9876543210" not in cleaned_resp
        cleaned_ctx = student_filter.sanitize_retrieved_context(line)
        assert "079-68261605" in cleaned_ctx and "9876543210" not in cleaned_ctx

    @pytest.mark.parametrize(
        "line",
        [
            "| **Dr. Arvindsinh Vaghela** | 09:00 - 10:00 hrs | 9426608600 | Sector 6A |",
            "| Mr. Chirag Patni | 03:30 PM - 12:00 AM | 9601846889 |",
            "| Ms. Nitu Singh Bhadouria | Mob: 9723611689 |",
            "| Mr. Jitendra Parmar, Assistant Manager - Hostel | HoR - Men / 544 | 9328994140 |",
            "- WhatsApp (messages only, not for calling): 7984809418",
            "Contact No: +91 9601846889",
        ],
    )
    def test_published_support_numbers_stay_visible(self, student_filter, line):
        assert student_filter.sanitize_retrieved_context(line) == line
        assert student_filter.filter_response_text(line) == line

    def test_support_number_does_not_expose_another_number_on_its_line(self, student_filter):
        line = "Nurse on duty 9601846889, Rahul 9876543210"
        for cleaned in (
            student_filter.sanitize_retrieved_context(line),
            student_filter.filter_response_text(line),
        ):
            assert "9601846889" in cleaned
            assert "9876543210" not in cleaned

    def test_unverified_variant_of_support_number_is_masked(self, student_filter):
        line = "Contact 9426008600"
        assert "9426008600" not in student_filter.sanitize_retrieved_context(line)
        assert "9426008600" not in student_filter.filter_response_text(line)

    def test_support_numbers_are_still_published_in_the_corpus(self):
        data = Path(__file__).resolve().parents[2] / "data"
        text = "".join(
            (data / name).read_text(encoding="utf-8")
            for name in ("infrastructure/medical_facility.md", "student_services/contact/contact_us.md")
        )
        assert {n for n in PUBLIC_SUPPORT_NUMBERS if n not in text} == set()

    def test_long_decimal_amounts_are_not_phone_numbers(self, student_filter):
        assert student_filter.sanitize_retrieved_context("Median salary 699999.9999999999") == "Median salary 699999.9999999999"
        assert "9876543210" not in student_filter.sanitize_retrieved_context("1.9876543210")

    @pytest.mark.parametrize(
        "query,blocked",
        [
            ("What is the campus doctor's phone number?", False),
            ("What is the nurse's contact number?", False),
            ("What is the admissions WhatsApp number?", False),
            ("What is the WhatsApp number of the convenor?", True),
            ("What is the doctor's daughter's phone number?", True),
            ("What is the doctor's personal mobile number?", True),
        ],
    )
    def test_students_can_ask_for_support_numbers(self, student_filter, query, blocked):
        assert student_filter.check_explicit_privacy_request(query)[0] is blocked
