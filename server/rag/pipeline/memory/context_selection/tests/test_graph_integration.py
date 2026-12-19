from pipeline.aura_chat_graph import AuraChatGraph


def test_unresolved_reference_is_clarified_before_graph_llm_or_tools():
    graph = object.__new__(AuraChatGraph)
    result = graph.chat("What about the second one?")
    assert result["status"] == "needs_clarification"
    assert result["failure_reason"] == "CONTEXT_UNRESOLVED"
    assert result["sources"] == []
