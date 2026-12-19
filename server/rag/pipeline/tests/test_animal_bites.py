from types import SimpleNamespace

from unittest.mock import Mock

import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.animal_bites import reports_animal_bite
from pipeline.memory.cache_scope import shared_cache_scope


@pytest.mark.parametrize("query", [
    "mereko Hostel mein bandar ne kaat liya. kya karu?",
    "Mujhe kutte ne kat liya",
    "A monkey bit me in the hostel",
    "I was bitten by a stray dog",
    "A cat scratched me",
])
def test_bite_uses_graph_but_never_shared_cache(query):
    assert shared_cache_scope(SimpleNamespace(question=query), SimpleNamespace(role="guest")) is None
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph._graph = Mock()
    graph._graph.invoke.return_value = {"result": {"answer": "From the SOP", "sources": [{"title": "SOP"}]}}
    result = graph.chat(query)
    graph._graph.invoke.assert_called_once()
    assert result["answer"] == "From the SOP"
    assert result["is_personal_data"]
    graph._graph.invoke.side_effect = RuntimeError("provider unavailable")
    assert "112" in graph.chat(query)["answer"]


@pytest.mark.parametrize("query", [
    "Hostel mein bandar hai", "What is a bit?", "The monkey didn't bite me", "snake bite",
    "Measure theoritic probability course file",
])
def test_other_questions_continue_to_graph(query):
    assert not reports_animal_bite(query)
