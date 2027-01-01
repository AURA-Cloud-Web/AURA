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
    assert f"QUESTION: {ASKED}" in prompt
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


# --- campus bookings are not calendar bookings
@pytest.mark.parametrize("q", ["How many days before can I cancel a hostel booking?",
    "Can I cancel my guest house booking?", "What are the library seat booking rules?"])
def test_campus_bookings_are_not_calendar_actions(q):
    from pipeline.timetable.agent import _is_phase2_calendar_query
    assert not _is_phase2_calendar_query(q)


@pytest.mark.parametrize("q", ["cancel my booking with Prof Das", "show my bookings", "cancel my meeting tomorrow"])
def test_control_calendar_bookings_still_reach_the_calendar(q):
    from pipeline.timetable.agent import _is_phase2_calendar_query
    assert _is_phase2_calendar_query(q)


@pytest.mark.parametrize("q,expected", [("who is the executive registrar", False), ("effective date of the policy", False),
    ("my calender for monday", True), ("resheduled my lecure", True)])
def test_ordinary_words_are_not_calendar_typos(q, expected):
    from pipeline.timetable.calendar_query_normalizer import _matches_fuzzy_calendar_token
    assert _matches_fuzzy_calendar_token(q) is expected


# --- keyword search alone, when neither the reranker nor dense search answers
def _hit(text, **extra):
    return {"id": "c1", "metadata": {"title": "Hostel Rules", "text": text}, "retrieval_fallback": True, **extra}


KEY_RULE = "A resident who loses the hostel room key pays a fine of Rs. 500 plus the cost of a new lock."
KEY_QUESTION = "What is the usual fine when a resident loses the hostel room key?"


def test_keyword_only_search_keeps_a_passage_missing_one_ordinary_word():
    from pipeline.retrieval.planned_retrieval import _keyword_only_matches
    assert _keyword_only_matches(KEY_QUESTION, [_hit(KEY_RULE)], ())


def test_control_keyword_only_search_stays_strict():
    from pipeline.retrieval.planned_retrieval import _keyword_only_matches
    assert not _keyword_only_matches(KEY_QUESTION, [_hit(KEY_RULE, dense_score=0.5)], ())
    assert not _keyword_only_matches(KEY_QUESTION, [_hit(KEY_RULE, cross_score=0.1)], ())
    assert not _keyword_only_matches("What is the fine for a lost hostel room key in Mumbai?", [_hit(KEY_RULE)], ())
    assert not _keyword_only_matches("What is the swimming pool membership fee?", [_hit(KEY_RULE)], ())


def test_events_are_counted_without_user_text():
    from api.metrics import ANSWER_EVENTS
    from pipeline.query_diagnostics import record_degraded
    counter = ANSWER_EVENTS.labels("degraded", "retrieval.test_reason")
    before = counter._value.get()
    record_degraded("retrieval.test_reason")
    assert counter._value.get() == before + 1


def test_several_questions_are_numbered_only_when_the_user_asked_several():
    from pipeline.generation.answer_generator import MULTI_QUESTION_ADDENDUM
    assert "one connected answer" in MULTI_QUESTION_ADDENDUM


# --- a wrong folder choice must not hide the best whole-corpus hit
def _rows(prefix, n):
    return [{"id": f"{prefix}{i}", "metadata": {}} for i in range(n)]


def test_top_whole_corpus_hit_survives_a_wrong_folder_choice():
    from pipeline.retrieval.planned_retrieval import keep_lane_leaders
    inside, best = _rows("in", 20), {"id": "best", "metadata": {}}
    kept = [c["id"] for c in keep_lane_leaders(inside, [*inside, best], [best], [best])]
    assert kept == [f"in{i}" for i in range(19)] + ["best"]


def test_control_lane_leaders_respect_filters_and_entity_matches():
    from pipeline.retrieval.planned_retrieval import keep_lane_leaders
    inside, best = _rows("in", 20), {"id": "best", "metadata": {}}
    # Absent from the fused list: an excluded folder or another programme removed it.
    assert keep_lane_leaders(inside, inside, [best], [best]) == inside
    assert keep_lane_leaders(inside, inside, [inside[0]], [inside[3]]) == inside
    named = [{**c, "entity_match": True} for c in inside]
    assert keep_lane_leaders(named, [*named, best], [best], []) == named


def test_planner_may_name_several_people():
    from pipeline.retrieval.folder_planner import validate_plan
    plan = {"intent": "public_rag", "safety": "safe", "sub_queries": [{
        "query": "Research areas of Asha Rao and Vikram Shah", "folders": ["faculty"],
        "entities": {"faculty_name": ["Asha Rao", "Vikram Shah", 7], "program_name": [], "course_code": ["IT101"]}}]}
    assert validate_plan(plan)["sub_queries"][0]["entities"] == {
        "faculty_name": ["Asha Rao", "Vikram Shah"], "course_code": "IT101"}


def test_default_namespace_is_counted_under_either_name(caplog):
    from pipeline.retrieval.pinecone_client import PineconeIndexAdapter
    adapter = PineconeIndexAdapter.__new__(PineconeIndexAdapter)
    adapter._timeout, adapter._namespace = 1.0, ""
    adapter._index = type("I", (), {"describe_index_stats": lambda self, timeout: {
        "namespaces": {"__default__": {"vector_count": 5}}}})()
    with caplog.at_level("WARNING"):
        adapter.check_bundle_size(5)
        assert not caplog.records
        adapter.check_bundle_size(6)
        assert "index_mismatch" in caplog.text


# --- a busy model must not be reported as missing information
def _situation_answer(text):
    generator = MagicMock()
    generator.generate.return_value = text
    state = {"query": "how long do I have to complain", "public_search": True, "query_type": "PUBLIC",
             "rag_context": '<doc id="1">File within 3 months.</doc>', "history": [], "sources": [],
             "folder_plan": {"intent": "public_rag", "guidance": "emergency"},
             "retrieval_result": {"context": "", "sources": [], "plan": {}}}
    AuraChatGraph._n_generate(SimpleNamespace(generator=generator), state)
    return state["result"]


def test_failed_model_is_not_reported_as_missing_information():
    from pipeline.generation.answer_generator import SOFT_FAILURE_ANSWER
    result = _situation_answer(SOFT_FAILURE_ANSWER)
    assert result["failure_reason"] == "SOFT_FAILURE_ANSWER" and "could not find" not in result["answer"]


def test_control_uncited_situation_advice_is_still_withheld():
    result = _situation_answer("You have one year.")
    assert result["failure_reason"] == "RETRIEVAL_EMPTY" and "one year" not in result["answer"]


def test_planner_prompt_cannot_be_copied_as_an_answer():
    import json
    from pipeline.retrieval.folder_planner import PROMPT, _PROMPT_FOLDERS
    shape = PROMPT.split("Every value comes from")[0]
    assert "BTech" not in shape
    for line in PROMPT.splitlines():
        if '" -> {' in line:  # every worked example is a valid plan
            plan = json.loads(line.split(" -> ", 1)[1])
            assert all(f in _PROMPT_FOLDERS for s in plan["sub_queries"] for f in s["folders"])


def test_prompt_rewrites_keep_earlier_rules():
    """Rules added by earlier fixes; a shorter prompt must not lose them."""
    from pipeline.generation.answer_generator import SYSTEM_PROMPT
    from pipeline.prompts.answer_context import CITATION_REMINDER
    from pipeline.retrieval.folder_planner import PROMPT
    assert "tied to that specific recipient or item" in SYSTEM_PROMPT and "If unspecified, say so" in SYSTEM_PROMPT
    assert "never cite unrelated documents" in CITATION_REMINDER and "order in time unknown" in CITATION_REMINDER
    assert "list each fee type found" in CITATION_REMINDER and "splits a total" in CITATION_REMINDER
    assert "when no DAU fact, personal record or calendar action is requested" in PROMPT
    assert "embedded systems" in PROMPT and "admissions for intake" in PROMPT
    assert "names its subject and the attribute" in PROMPT
