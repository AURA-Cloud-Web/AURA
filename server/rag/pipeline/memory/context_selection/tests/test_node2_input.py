from pipeline.input_processing import InputProcessor
from pipeline.memory.context_selection import SelectionRequest, select_context


def test_selector_accepts_processedquery_and_uses_constraints_as_relevance_features():
    processed = InputProcessor().process({"query": "What about IT314?"})
    result = select_context(SelectionRequest(query=processed, history=(
        {"role": "user", "content": "I asked about IT314."},
        {"role": "assistant", "content": "IT314 is a second-year course."},
        {"role": "user", "content": "Where is the library?"},
        {"role": "assistant", "content": "The library is in the learning commons."},
    ), user_id="u1", thread_id="t1"))
    assert result.selected_turns
    assert any("IT314" in turn.content for turn in result.selected_turns)
