"""Lexical fallback for document questions with explicit local evidence."""
import pytest

from pipeline.retrieval.relevance import fallback_relevance


def passage(title, body, **metadata):
    return dict(title=title, text=f"Document Title: {title}\n{body}", **metadata)


@pytest.mark.parametrize("question, source", [
    ("Who leads the Optical Systems Centre?", passage("Optical Systems Centre", "The centre is led by its chair.")),
    ("Who chose the festival winner?", passage("Festival winner", "The winner was chosen by the jury.")),
    ("What is the expansion of ABC in the lab rules?", passage("Lab Rules", "Applied Biology Centre (ABC)")),
    ("What does ABC stand for in the charter?", passage("Charter", "ABC (Applied Biology Centre)")),
    ("What is the full name of ABC in the regulations?",
     passage("ABC Regulations", "H2: Applied Biology Centre", h2="Applied Biology Centre")),
    ("Which year is the housing handbook for?", passage("Housing Handbook 2023-24", "Residents should register.")),
    ("When was the safety circular issued?", passage("Safety Circular", "12 June 2025\nRegistration is open.")),
    ("Which subject is combined with Optical Design in the seminar?",
     passage("Seminar on Optical Design and Imaging", "Starts Monday.")),
])
def test_document_questions_keep_supported_passages(question, source):
    assert fallback_relevance(question, source) > 0


@pytest.mark.parametrize("question, source", [
    ("Who leads the Optical Systems Centre?", passage("Optical Systems Centre", "Research topics.")),
    ("What does ABC stand for in the charter?", passage("Lab Rules", "ABC (Applied Biology Centre)")),
    ("What is the expansion of XYZ in the lab rules?", passage("Lab Rules", "XYZ (Applied Biology Centre)")),
    ("What is the full name of ABC in the regulations?",
     passage("ABC Regulations", "H2: Applied Biology Lab", h2="Applied Biology Lab")),
    ("Which year is the housing handbook for?", passage("Housing Handbook", "Rules.", scraped_date="2026-01-01")),
    ("Which year is the housing handbook for?", passage("Housing Handbook 2023-28", "Rules.")),
    ("When was the safety circular issued?", passage("Safety Circular", "Apply by 12 June 2025.")),
    ("When was the safety circular issued?", passage("Safety Circular", "A meeting took place.\n12 June 2025")),
    ("Which subject is combined with Optical Design in the seminar?",
     passage("Seminar on Optical Design", "A camera and tripod.")),
    ("Which subject is combined with Optical Design in the workshop?",
     passage("Seminar on Optical Design and Imaging", "Workshop details to follow.")),
])
def test_unrelated_or_missing_evidence_does_not_qualify(question, source):
    assert fallback_relevance(question, source) == 0
