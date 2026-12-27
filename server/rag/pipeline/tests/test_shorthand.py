"""Shorthand in a short question, read against one passage."""
import pytest

from pipeline.retrieval.relevance import fallback_relevance
from pipeline.retrieval.shorthand import plain_wording

ALUMNUS = {"title": "DA-IICT Alumni Batch 2011 Part 9",
           "text": "Name: Asha Rao. Programme: B.Tech. Role: Vice President. Company: Tata Consultancy Services. City: Pune"}
COMPANY = {"title": "NIRF UG campus Placement",
           "text": "Name of the Company: Success Factors. No of students recruited: 2. Median salary offered: 600000"}
SCHOLAR = {"title": "Doctoral Scholars", "h2": "Asha Rao", "text": "- Advisor: Prof. Dev Nair\n- Year of Joining : July, 2017"}
MEMBER = {"title": "Core Members", "h2": "Committee / Club: HOSTEL MANAGEMENT COMMITTEE", "text": "Name: Asha Rao. Role: Member"}


@pytest.mark.parametrize(("question", "passage"), [
    ("asha rao tcs", ALUMNUS),
    ("asha rao vp", ALUMNUS),
    ("asha rao 2011 passout", ALUMNUS),
    ("asha rao designation", ALUMNUS),
    ("success factors package", COMPANY),
    ("asha rao phd guide", SCHOLAR),
    ("asha rao hmc", MEMBER),
])
def test_shorthand_matches_the_record_that_spells_it_out(question, passage):
    assert fallback_relevance(question, passage) == 0
    assert fallback_relevance(plain_wording(question, passage), passage) > 0


@pytest.mark.parametrize(("question", "passage"), [
    ("asha rao sbi", ALUMNUS),
    ("neel rao tcs", ALUMNUS),
    ("asha rao 2014 passout", ALUMNUS),
    ("success factors package", ALUMNUS),
    ("tesla package", COMPANY),
    ("asha rao spc", MEMBER),
])
def test_another_person_company_year_or_club_still_does_not_match(question, passage):
    assert fallback_relevance(plain_wording(question, passage) or question, passage) == 0


def test_ordinary_words_are_not_read_as_initials():
    assert plain_wording("can any student act", {"title": "Clubs", "text": "Cultural Affairs Network. Annual New Year. Art Craft Team"}) is None
