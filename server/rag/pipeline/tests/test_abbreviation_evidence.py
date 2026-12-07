from pipeline.retrieval.abbreviations import definitions, requested_abbreviation
from pipeline.retrieval.relevance import fallback_relevance


def test_both_definition_orders_and_unrelated_parentheses():
    text = 'Radio Lab (RL) and ABC (Applied Biology Centre). ABC (closed for repairs).'
    assert list(definitions(text)) == ['RL', 'ABC']
    assert not list(definitions('The XZ laboratory (closed for repairs).'))
    assert fallback_relevance('What does rl stand for?', {'text': text}) == 1
    assert fallback_relevance('What does XZ stand for?', {'text': text}) == 0


def test_qualified_queries_keep_their_scope():
    assert requested_abbreviation('What does ABC stand for in the transport policy?') is None
    assert requested_abbreviation('What time does ABC open?') is None



def test_definition_in_prose_preserves_existing_lexical_match():
    assert fallback_relevance('What is the full form of RL?', {
        'text': 'The full form of RL is Radio Lab.'
    }) == 1
