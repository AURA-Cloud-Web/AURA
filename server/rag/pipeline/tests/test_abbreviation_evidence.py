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


def test_bare_acronym_and_dotted_prefix_definitions():
    bmp_text = 'B.Tech Mini Project (BMP) is a course offered to B.Tech (ICT) students.'
    assert 'BMP' in list(definitions(bmp_text))
    assert requested_abbreviation('what is BMP?') == 'BMP'
    assert requested_abbreviation('What is the BTP at DAU?') == 'BTP'
    assert requested_abbreviation('What is robotics?') is None
    assert fallback_relevance('what is BMP?', {'text': bmp_text}) == 1
    assert fallback_relevance('What is MBBS?', {'text': bmp_text}) == 0
