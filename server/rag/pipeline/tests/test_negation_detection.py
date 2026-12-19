from pipeline.input_processing import InputProcessor


def test_action_constraint_preserves_negation_and_target():
    result = InputProcessor().process({"query": "Don’t cancel my IT-314 class."})
    assert len(result.constraints) == 1
    constraint = result.constraints[0]
    assert constraint.action == "cancel"
    assert constraint.polarity == "negated"
    assert "IT-314" in constraint.target


def test_quoted_instruction_is_not_promoted_to_action():
    result = InputProcessor().process({"query": "The email said ‘cancel the class’, but I did not ask that."})
    assert not result.constraints
    assert "action_appears_in_quoted_text" in result.ambiguity_flags


def test_uncertain_action_is_labeled_uncertain_not_affirmed():
    result = InputProcessor().process({"query": "Maybe cancel my Monday class if possible."})
    assert result.constraints[0].polarity == "uncertain"
    assert "uncertain_action_polarity" in result.ambiguity_flags


def test_postposed_hindi_negation_is_preserved():
    result = InputProcessor().process({"query": "मेरा IT-314 वर्ग रद्द मत करें।"})
    assert result.constraints[0].polarity == "negated"


def test_reported_unquoted_action_is_not_promoted_to_instruction():
    result = InputProcessor().process({"query": "The email said cancel my IT-314 class."})
    assert not result.constraints
    assert "action_appears_in_reported_speech" in result.ambiguity_flags
    reported = [s for s in result.protected_spans if s.kind == "reported_speech"]
    assert reported and "said cancel my IT-314 class" in reported[0].text


def test_according_to_attribution_span_stops_at_comma():
    query = "According to DAU's About Us page, what CGPA out of four did its 2023 accreditation receive?"
    result = InputProcessor().process({"query": query})
    reported = [s for s in result.protected_spans if s.kind == "reported_speech"]
    assert len(reported) == 1
    assert reported[0].text == "According to DAU's About Us page"
    assert any(s.kind == "number" and s.text == "2023" for s in result.protected_spans)
