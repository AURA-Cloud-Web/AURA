from types import SimpleNamespace

import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.animal_bites import animal_bite_response
from pipeline.memory.cache_scope import shared_cache_scope


@pytest.mark.parametrize("query", [
    "mereko Hostel mein bandar ne kaat liya. kya karu?",
    "Mujhe kutte ne kat liya",
    "A monkey bit me in the hostel",
    "I was bitten by a stray dog",
    "A cat scratched me",
])
def test_bite_guidance_before_graph_and_shared_cache(query):
    assert shared_cache_scope(SimpleNamespace(question=query), SimpleNamespace(role="guest")) is None
    graph = AuraChatGraph.__new__(AuraChatGraph)
    result = graph.chat(query, history=[{"role": "user", "content": "hostel"}])
    assert result["is_personal_data"]
    assert all(word in result["answer"] for word in ("15 minute", "rabies", "112", "079-68261544"))
    assert result["sources"][0]["path"] == "data/student_services/medical_assistance_sop.md"
    assert result["sources"][1]["url"].startswith("https://www.who.int/")


@pytest.mark.parametrize("query", [
    "Hostel mein bandar hai", "What is a bit?", "The monkey didn't bite me", "snake bite",
    "Measure theoritic probability course file",
])
def test_other_questions_continue_to_graph(query):
    assert animal_bite_response(query) is None
