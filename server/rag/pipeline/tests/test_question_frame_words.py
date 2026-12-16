"""Question verbs such as "publish" or "write" are not evidence the passage must repeat."""
import pytest

from pipeline.retrieval.relevance import fallback_relevance

PUBLICATIONS = {
    'title': 'Arpit Rana', 'h2': 'Publications', 'relative_path': 'data/faculty/arpit_rana.md',
    'text': 'Faculty Name: Arpit Rana\n* Arpit Rana and Derek Bridge. 2018. Explanations that are '
            'Intrinsic to Recommendations. 26th ACM Conference on User Modeling.',
}
GROUP_PAPER = {
    'title': 'Research Paper by Mayank Patel, Nitish Yadav, Minal Bhise',
    'relative_path': 'data/research/paper.md',
    'text': "A Distributed Databases Research Group's work by Mayank Patel, Nitish Yadav, Minal Bhise "
            'on "Workload aware Cost-based Partial Loading of Raw Data" was accepted.',
}
TOOL = {
    'title': 'Saurabh Tiwari', 'h2': 'Publications', 'relative_path': 'data/faculty/saurabh_tiwari.md',
    'text': 'Kushagra Pathak, Parita Patel, Mital Kamani and Saurabh Tiwari. Inclusivity Checker: '
            'A Testing Tool to Detect Inclusivity Bugs in Websites.',
}


@pytest.fixture
def relaxed(monkeypatch):
    monkeypatch.setenv('AURA_RAG_QUALITY_GUARDS', 'true')
    monkeypatch.setenv('AURA_RAG_RELAX_QUESTION_WORDS', 'true')


@pytest.mark.parametrize(('question', 'metadata'), [
    ('What did Arpit Rana publish with Derek Bridge?', PUBLICATIONS),
    ('Which paper did Mayank Patel and Minal Bhise write?', GROUP_PAPER),
    ('What testing tool did Saurabh Tiwari build for inclusivity bugs?', TOOL),
])
def test_question_verbs_do_not_hide_the_passage(relaxed, question, metadata):
    assert fallback_relevance(question, metadata) > 0


@pytest.mark.parametrize(('question', 'metadata'), [
    ('What did Arpit Rana publish with Geoffrey Hinton?', PUBLICATIONS),
    ('Which paper did Mayank Patel and Anil Roy write?', GROUP_PAPER),
    ('What did Rana publish?', PUBLICATIONS),
    ('When did Ana join the optics lab?', {'text': 'Ana joined the robotics lab in March.'}),
])
def test_names_and_subjects_are_still_required(relaxed, question, metadata):
    assert fallback_relevance(question, metadata) == 0


@pytest.mark.parametrize('flags', [{}, {'AURA_RAG_QUALITY_GUARDS': 'true'}])
def test_off_by_default(monkeypatch, flags):
    monkeypatch.delenv('AURA_RAG_RELAX_QUESTION_WORDS', raising=False)
    for key, value in flags.items():
        monkeypatch.setenv(key, value)
    assert fallback_relevance('What did Arpit Rana publish with Derek Bridge?', PUBLICATIONS) == 0
