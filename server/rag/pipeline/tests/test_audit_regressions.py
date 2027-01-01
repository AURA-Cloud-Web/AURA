"""Everyday questions that were refused, misrouted, reworded or cautioned wrongly.

The test_control_* cases hold what the guards must keep doing.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.generation.answer_generator import AnswerGenerator
from pipeline.generation.grounding_notices import UNSUPPORTED_FIGURES_NOTICE
from pipeline.input_processing.spelling import correct_spelling
from pipeline.intent_planning.classification import WRITE
from pipeline.retrieval.folder_planner import resolve_faculty_initials, validate_plan
from pipeline.timetable.agent import is_own_timetable_query
from privacy_filter import ResponsePrivacyFilter

def blocked(q):
    f = ResponsePrivacyFilter(user_role="guest")
    return [getattr(f, n) for n in dir(f) if n.startswith("check")][0](q)[0]

# --- privacy: a phone as an object
@pytest.mark.parametrize("q", ["Can I keep a switched off mobile phone with me in the examination hall?",
    "Is it okay to have a mobile phone during exams?", "What is the penalty for having a phone in the exam?",
    "Can students keep phones in the exam hall?", "Is there mobile network coverage in hostels?",
    "Who do I call for a lost mobile phone?", "Is it okay to have a mobile phone with me during an exam?",
    "Are phones allowed in the exam hall, and what is the punishment if I carry one?",
    "Mobile phones in examination hall rule", "Exam malpractice possession of cell phone supplementary exam eligibility",
    "Can a student expelled from the exam hall for having a phone write the supplementary exam of that course?"])
def test_phone_as_object_is_not_refused(q): assert not blocked(q)

@pytest.mark.parametrize("q", ["Give me Rahul's mobile number", "What is the phone number of my classmate Priya?",
    "Do you have Rahul's mobile?", "Can I have the mobile number of the convener during exams?",
    "Can I have the phone of Rahul in the exam hall list?", "My phone is lost, give me Rahul's number",
    "share the personal number of Prof Das", "Can I keep a phone in the exam hall and what is Rahul's mobile number?",
    "I have a phone in class, tell me his number", "Is there mobile coverage in hostel and what is Priya's phone number?",
    "have a phone in the lab, what is the student convener's mobile", "whatsapp number of the SBG convener",
    "mobile phone in exam cell of Rahul, tell me the number", "possession of phone of Rahul"])
def test_control_private_numbers_stay_blocked(q): assert blocked(q)

# --- spelling
IDF = {w: 5.0 for w in "belore pleased though ether launches lunch motorcycles registration hostel library calendar".split()}
@pytest.mark.parametrize("w", ["before", "please", "through", "either", "lunches"])
def test_correct_english_is_left_alone(w): assert correct_spelling(f"what {w} it", IDF, 27646).split()[1] == w
@pytest.mark.parametrize("bad,good", [("registraton", "registration"), ("calender", "calendar"), ("libary", "library")])
def test_control_real_typos_are_still_fixed(bad, good): assert good in correct_spelling(f"the {bad} here", IDF, 27646)

# --- Hinglish routing
@pytest.mark.parametrize("q", ["Autumn 2026-27 ke liye registration kab hai?", "convocation kab hai?", "mess ka khana kab hai?"])
def test_public_kab_hai_is_not_a_personal_timetable(q): assert not is_own_timetable_query(q)
@pytest.mark.parametrize("q", ["meri next class kab hai", "kab free hu", "aaj ki class kab hai meri class", "kal kya hai", "my next class"])
def test_control_own_timetable_still_detected(q): assert is_own_timetable_query(q)

# --- "book" as a noun
@pytest.mark.parametrize("q", ["Can I take a reference book back to my room for a night?", "What if I lose a library book?",
    "Is the book fine refundable?"])
def test_noun_book_is_not_a_write(q): assert not WRITE.search(q)
@pytest.mark.parametrize("q", ["book a room for tomorrow", "Please book my slot", "Book meeting at 5 pm", "I want to book the auditorium", "cancel my booking and delete it"])
def test_control_booking_is_a_write(q): assert WRITE.search(q)

# --- planner output repair
def p(f, e=None): return {"intent": "public_rag", "safety": "safe", "sub_queries": [{"query": "late fee", "folders": f, "entities": e or {}}]}
@pytest.mark.parametrize("f", [["hostel"], ["Academics"], ["library"], ["policies", "made_up"], ["policies", "student_services", "academics"], "policies"])
def test_repairable_folders_do_not_reject_the_plan(f): assert validate_plan(p(f))["sub_queries"][0]["folders"]
@pytest.mark.parametrize("f", [["made_up"], [], None])
def test_control_unusable_folders_are_rejected(f):
    with pytest.raises(ValueError): validate_plan(p(f))
def test_control_four_questions_are_not_silently_cut():
    d = p(["policies"]); d["sub_queries"] *= 4
    with pytest.raises(ValueError): validate_plan(d)
M = {"SC": ["Samaresh Chatterji", "Sanjay Chaudhary"]}
def test_initials_before_a_surname_are_not_a_code(): assert resolve_faculty_initials("Prof SC Sahasrabudhe", M)[1] is None
def test_control_bare_initials_still_ask(): assert resolve_faculty_initials("email of Prof SC", M)[1]

# --- figure/date caution
def notice(ans, body, attrs=""):
    return AnswerGenerator._grounding_notice(ans, f'<doc id="1" title="T" {attrs}>\n{body}\n</doc>', {1}, True)
@pytest.mark.parametrize("ans,body,attrs", [
    ("The tuition fee is ₹1,92,500.", "Tuition Fee. Amount: 1,92,500", ""),
    ("The fellowship is ₹35,000 to ₹40,000.", "PhD Fellowship 35,000-40,000 Per Month", ""),
    ("It costs ₹1.05 lakh.", "Fee: Rs. 1,05,000", ""),
    ("The 2026 fee is ₹500.", "The fee is ₹500", 'rule_year="2026"'),
    ("Classes begin on 22 July 2026.", "Classes begin 22 July", 'rule_year="2026"'),
    ("The fest is on 5 March.", "The fest is on 5 March 2027", ""),
    ("It runs from 7 December 2026 to 21 December 2026.", "Registration: 7-21 December 2026", ""),
    ("The date is 2 December 2026.", "Date: 2-Dec-2026", ""), ("The date is 2 December 2026.", "Date: 02.12.2026", ""),
    ("A student may 2 times apply.", "twice", "")])
def test_correct_figures_get_no_caution(ans, body, attrs): assert notice(ans, body, attrs) == ""
@pytest.mark.parametrize("ans,body", [("The fee is ₹2,92,500.", "Tuition Fee. Amount: 1,92,500"),
    ("The fee is ₹1.15 lakh.", "Fee: Rs. 1,05,000"), ("It is on 6 March 2027.", "The fest is on 5 March 2027"),
    ("It is on 5 March 2026.", "The fest is on 5 March 2027"), ("It ends 22 December 2026.", "Registration: 7-21 December 2026"),
    ("The fine is ₹75.", "The fine is ₹50")])
def test_control_wrong_figures_are_still_flagged(ans, body): assert notice(ans, body) == UNSUPPORTED_FIGURES_NOTICE


# --- the user's own words reach the answer model
def _prompt(query, **kwargs):
    captured = {}
    client = MagicMock()
    client.base_url = "http://inference.test/v1"
    client.chat.completions.create.side_effect = lambda **sent: (
        captured.update(sent)
        or SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Fee is X. [1]"))]))
    with patch("pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
               side_effect=lambda fn, max_retries=5, **_: fn(client)):
        AnswerGenerator().generate(query=query, context='<context><doc id="1">Fee is X.</doc></context>',
                                   plan={"retrieval_intent": "general", "entities": {}}, **kwargs)
    return captured["messages"][-1]["content"]


ASKED = "List the library late fees in a table with two columns."


def test_answer_model_sees_the_users_words_and_the_search_rewrite():
    prompt = _prompt("Library late fees", original_question=ASKED)
    assert f"answer this): {ASKED}" in prompt
    assert "1. Library late fees" in prompt


def test_several_searches_for_one_question_are_not_presented_as_several_questions():
    prompt = _prompt("Fee A Fee B", original_question=ASKED, questions=["Fee A", "Fee B"])
    assert ASKED in prompt and "1. Fee A\n2. Fee B" in prompt
    assert "QUESTIONS (answer every one" not in prompt


def test_control_unchanged_and_transform_questions_keep_the_plain_prompt():
    assert f"QUESTION: {ASKED}" in _prompt(ASKED, original_question=ASKED)
    assert "QUESTION: Shorten the reply" in _prompt(
        "Shorten the reply", original_question="shorter please", followup_type="transform_previous")


def test_graph_hands_the_users_words_to_the_generator():
    generator = MagicMock()
    generator.generate.return_value = "Fee is X. [1]"
    state = {"query": ASKED, "standalone_query": "Library late fees", "public_search": True,
             "query_type": "PUBLIC", "rag_context": '<doc id="1">Fee is X.</doc>', "history": [],
             "retrieval_result": {"context": "", "sources": [], "plan": {}}}
    AuraChatGraph._n_generate(SimpleNamespace(generator=generator), state)
    sent = generator.generate.call_args.kwargs
    assert sent["original_question"] == ASKED and sent["query"] == "Library late fees"
