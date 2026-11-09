"""ERPContextBuilder.build() used to fabricate a specific, plausible-looking
student profile -- literally "B.Tech. (ICT)", dept "ICT", batch "2023",
semester 5 -- whenever erp_results had no "profile" entry, and present it
under a header claiming "Source: DAU ERP System (live, real-time data as of
this request)". This fired far more often than "ERP lookup failed" implies:
_fetch_erp_data in aura_chat_graph.py only populates erp_results["profile"]
when the classifier's requested fields include "profile" specifically, so
an ordinary "what is my CGPA?" query (fields=["cgpa"]) never has one either.
SimpleIdentity has no batch_year attribute at all, so batch_year rendered as
the literal "2023" for every student, unconditionally.
"""

from types import SimpleNamespace

import pytest

from erp_context_builder import ERPContextBuilder

FAKE_DEFAULTS = ("B.Tech. (ICT)", "ICT", "2023")


def _identity(**kwargs):
    defaults = dict(
        full_name=None, roll_number=None, erp_id=None, program=None,
        dept=None, branch=None, batch_year=None, current_sem=None,
        current_semester=None,
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _access_result(scope_type="self"):
    return SimpleNamespace(scope_type=scope_type)


# ── The core bug: no fabricated defaults, ever ───────────────────────────

def test_no_erp_data_and_bare_identity_shows_no_fabricated_profile():
    """Nothing genuine is known -- the profile section must be omitted
    entirely, not filled with plausible-sounding guesses."""
    identity = _identity(erp_id="S1")  # only erp_id known, everything else None
    erp_results = {"cgpa": {"cgpa": 8.5, "as_of_semester": 4}}  # non-empty: past the `if not erp_results` guard
    result = ERPContextBuilder().build(erp_results, identity, _access_result())
    for fake in FAKE_DEFAULTS:
        assert fake not in result, f"fabricated default {fake!r} leaked into the context"
    assert "Semester 5" not in result


def test_query_for_cgpa_only_does_not_fabricate_a_profile_section():
    """The common real-world trigger: _fetch_erp_data only adds a "profile"
    key when it was specifically requested, so a plain CGPA question left
    erp_results with no "profile" key at all -- and the old code treated
    that exactly like a failed profile lookup."""
    identity = _identity(erp_id="S1")
    erp_results = {"cgpa": {"cgpa": 8.5, "as_of_semester": 4}}  # no "profile" key
    result = ERPContextBuilder().build(erp_results, identity, _access_result())
    for fake in FAKE_DEFAULTS:
        assert fake not in result
    assert "8.5" in result  # the real data that WAS fetched still renders


def test_batch_year_is_never_the_literal_2023_when_identity_lacks_it():
    """SimpleIdentity has no batch_year attribute at all -- this must never
    silently become the literal fallback string '2023' for every student."""
    identity = _identity(erp_id="S1", full_name="A Student")
    erp_results = {"cgpa": {"cgpa": 8.5, "as_of_semester": 4}}
    result = ERPContextBuilder().build(erp_results, identity, _access_result())
    assert "2023" not in result


def test_identitys_own_real_attributes_are_still_shown_when_present():
    """The fix removes FABRICATION, not the legitimate use of the session's
    own known identity fields."""
    identity = _identity(
        erp_id="202301001", full_name="Priya Shah", program="B.Tech. (CSE)",
        dept="CSE", current_sem=6,
    )
    erp_results = {"cgpa": {"cgpa": 8.0, "as_of_semester": 6}}  # non-empty: past the `if not erp_results` guard
    result = ERPContextBuilder().build(erp_results, identity, _access_result())
    assert "Priya Shah" in result
    assert "B.Tech. (CSE)" in result
    assert "CSE" in result
    assert "Semester 6" in result
    assert "B.Tech. (ICT)" not in result  # the old hardcoded default, specifically


def test_missing_fields_render_as_na_not_none_or_a_guess():
    """A field genuinely unknown even after the identity fallback must show
    as the existing honest 'N/A' placeholder, not the Python literal 'None'
    (which a naive `del`-free None-passthrough would have produced) and
    never a fabricated value."""
    identity = _identity(erp_id="S1", full_name="Priya Shah")  # no program/dept/batch/sem
    erp_results = {"cgpa": {"cgpa": 8.0, "as_of_semester": 6}}
    result = ERPContextBuilder().build(erp_results, identity, _access_result())
    assert "None" not in result
    assert "N/A" in result
    for fake in FAKE_DEFAULTS:
        assert fake not in result


def test_real_erp_profile_data_takes_priority_over_identity_fallback():
    identity = _identity(erp_id="202301001", program="Wrong Program")
    erp_results = {"profile": {
        "full_name": "Real Name", "roll_number": "202301001",
        "program": "B.Tech. (ICT)", "dept": "ICT",
        "batch_year": "2022", "current_semester": 5,
    }}
    result = ERPContextBuilder().build(erp_results, identity, _access_result())
    assert "Real Name" in result
    assert "2022" in result  # the REAL batch year from ERP, not a guess


def test_no_identity_and_no_erp_data_produces_no_profile_section_at_all():
    result = ERPContextBuilder().build({}, None, _access_result())
    assert "Student Profile:" not in result


@pytest.mark.parametrize("erp_results", [{}, {"profile": None}, {"profile": {}}])
def test_every_form_of_missing_profile_data_is_handled_the_same_safe_way(erp_results):
    identity = _identity(erp_id="S1")
    result = ERPContextBuilder().build(erp_results, identity, _access_result())
    for fake in FAKE_DEFAULTS:
        assert fake not in result


def test_empty_erp_results_and_no_identity_returns_empty_string():
    assert ERPContextBuilder().build({}, None, _access_result()) == ""
