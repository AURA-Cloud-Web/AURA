"""English search words for Hinglish questions when the planner is unavailable."""
import pytest

from pipeline.retrieval.hinglish_search import english_search_text


@pytest.mark.parametrize(("question", "expected"), [
    ("hostel ki fees kitni hai", "how much hostel fees"),
    ("library subah kitne baje khulti hai", "library morning what time open"),
    ("Arpit Rana kaun hai", "who is Arpit Rana"),
    ("class ke 20 din baad chhod diya to kitna paisa wapas", "how much class 20 day after refund"),
    ("IT462 kaun padhata hai", "who is IT462 teach"),
    ("raat ko hostel wapas kab tak aana hai", "when night hostel return"),
    ("ambulance ka number do campus ka", "ambulance number campus"),
    ("fries kitne ke hai", "fries price"),
    ("manchurian kitne ka hai canteen me", "manchurian price canteen"),
    ("kitne ke students hai", "how many students"),
    ("samosa ka rate", "samosa price"),
    ("registrar ka naam aur email", "registrar name email"),
    ("dahi puri kitne ki hai", "dahi puri price"),
    ("pani puri ka rate", "pani puri price"),
    ("puri fees kitni hai", "how much full fees"),
    ("buzzquiz me kitne log aaye", "buzzquiz how many"),
    ("athletic track kitna lamba hai", "how much athletic track length"),
])
def test_campus_words_are_translated_and_grammar_is_dropped(question, expected):
    assert english_search_text(question) == expected


def test_a_final_kya_marks_a_yes_no_question_not_what():
    assert english_search_text("kya main hostel me cooking kar sakta hu kya?").split().count("what") == 1
    assert "what" not in english_search_text("hostel me kutta rakh sakte hai kya")


def test_a_personal_question_stays_personal():
    assert "my" in english_search_text("meri fees kitni hai").split()


@pytest.mark.parametrize("question", [
    "", None, "What are the hostel fees?", "Who is the main contact for the band club?",
    "How do I apply to do an MTech?", "Is there a logo for the university?", "kya hai",
    "What is the interest rate?", "samosa rate",
    "there is water leaking in my hostel room at night, supervisor ka number do",
])
def test_english_or_empty_questions_are_left_alone(question):
    assert english_search_text(question) is None
