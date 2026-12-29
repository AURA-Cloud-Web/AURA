"""Recall short parent-document sections without another hosted request."""
import json
from types import SimpleNamespace as NS

import pytest

from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
from pipeline.retrieval import planned_retrieval as pr
from pipeline.retrieval.topic_query import topic_query


@pytest.mark.parametrize(('query', 'expected'), [
    ('What is the vision of Dhirubhai Ambani University?', 'vision'),
    ('What is DA-IICT sports vision?', 'sports vision'),
    ("What are DAU's M.Tech ICT requirements?", 'm tech ict requirements'),
    ('DAU hostel fees', 'hostel fees'),
    ('What is DAU?', None),
    ('What is the sports vision?', None),
    ('Explain SQL joins', None),
])
def test_topic_view_preserves_the_requested_subject(query, expected):
    assert topic_query(query) == expected


@pytest.mark.parametrize('rank', [1, 5, 6, 10])
def test_bounded_topic_view_survives_parent_name_dominance(rank):
    original = [{'id': f'parent-{i}'} for i in range(30)]
    topical = [{'id': f'topic-{i}'} for i in range(10)]
    candidates = pr.cap_candidates(original + topical, topical)
    assert len(candidates) == 30
    assert topical[rank - 1] in candidates
    assert original[:20] == candidates[:20]


def test_short_section_reaches_reranker_without_widening_access(tmp_path, monkeypatch):
    rows = [{"chunk_id": f"distractor-{i}", "title": "Department at Dhirubhai Ambani University",
             "h2": "Vision", "text": "Dhirubhai Ambani University department vision and activities " * 5,
             "relative_path": f"data/infrastructure/d{i}.md", "authorization": ["public"]}
            for i in range(40)]
    rows += [{"chunk_id": "institution", "title": "About us", "h2": "Vision",
              "text": "Vision: Build a society of learning.", "relative_path": "data/academics/about.md",
              "authorization": ["public"]},
             {"chunk_id": "restricted", "title": "Vision", "text": "Vision of internal systems.",
              "relative_path": "data/policies/private.md", "authorization": ["superadmin"]}]
    rows += [{"chunk_id": f"unrelated-{i}", "text": "Laboratory equipment and student transport.",
              "relative_path": f"data/infrastructure/u{i}.md", "authorization": ["public"]} for i in range(80)]
    path = tmp_path / 'metadata.json'
    path.write_text(json.dumps(rows), encoding='utf-8')
    bm25 = BM25Retriever(str(path))
    query = 'What is the vision of Dhirubhai Ambani University?'
    assert 'institution' not in {c['id'] for c in bm25.retrieve(query, top_k=30)}
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(bm25=bm25, index=None)
    pipeline.entity_retriever = NS(retrieve_by_entities=lambda *a, **kw: [])
    pipeline.builder = ContextBuilder()
    pipeline._multi_pool = ContextThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr('pipeline.retrieval.artifacts.require_bundle', lambda: {})
    monkeypatch.setenv('RERANKER_MODE', 'pinecone')
    monkeypatch.setattr(pr, '_rerank_retry_at', 0.0)
    seen = []
    def rerank(question, candidates):
        assert question == query
        seen.extend(candidates)
        return [{**c, 'relevance_score': .9 if c['id'] == 'institution' else .001} for c in candidates]
    monkeypatch.setattr(pr, 'hosted_rerank', rerank)
    plan = {'sub_queries': [{'query': query, 'folders': ['academics'], 'entities': {}}]}
    try:
        result = pr.retrieve_planned(pipeline, plan)
    finally:
        pipeline._multi_pool.shutdown()
    assert 'institution' in {c['id'] for c in seen}
    assert 'restricted' not in {c['id'] for c in seen}
    assert len(seen) <= 30
    assert [c['id'] for c in result['chunks']] == ['institution']
    assert result['retrieval_queries'][0]['topic_query'] == 'vision'

    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[4] / 'scripts/check_quality_recall.py'
    spec = importlib.util.spec_from_file_location('quality_recall', path)
    diagnostic = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(diagnostic)
    report = diagnostic.probe(bm25, [{'id': 'short-section', 'question': query,
        'expected_answer': 'Build a society of learning', 'document': 'data/academics/about.md'}])
    assert report['provider_calls'] == 0
    assert report['cases'][0]['original_ranks'] == []
    assert report['cases'][0]['in_reserved_topic_slots']

@pytest.mark.parametrize(("question", "expected"), [
    ("What is the vision of DAU?", "Vision"),
    ("What is Dhirubhai Ambani University's mission?", "Mission"),
    ("What is the quality policy of DA-IICT?", "Quality Policy"),
    ("When was the B.Tech Honours program in ICT with Computational Science minor launched?", "Milestones"),
    ("When did the Computational Science minor policy become effective?", None),
    ("When was the Quantum Computing minor launched?", None),
    ("What is the Sports Complex vision at DAU?", None),
    ("What is the IQAC mission at DAU?", None),
])
def test_legacy_institutional_evidence_preserves_owner_and_event(tmp_path, question, expected):
    path = "data/academics/about_us.md"
    rows = [
        {"chunk_id": heading, "h2": heading, "text": content, "relative_path": path,
         "authorization": ["public"]}
        for heading, content in [
            ("Vision", "University vision"), ("Mission", "University mission"),
            ("Quality Policy", "University quality policy"),
            ("Milestones", "Launched B Tech (Honours) Program in ICT with Computational Science as minor."),
        ]
    ]
    rows.extend([{**rows[0], "chunk_id": "private", "authorization": ["superadmin"]},
                 {**rows[0], "chunk_id": "sports", "relative_path": "data/infrastructure/sports_complex.md"}])
    metadata = tmp_path / "metadata.json"
    metadata.write_text(json.dumps(rows), encoding="utf-8")
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(bm25=BM25Retriever(str(metadata)))
    hit = pipeline._institutional_evidence(question, ["public"], None)
    assert (hit["id"] if hit else None) == expected


def test_legacy_guest_context_leads_with_the_requested_vision(tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "false")
    monkeypatch.setenv("AURA_MMR_ENABLED", "false")
    monkeypatch.setenv("AURA_COMPRESSION_ENABLED", "false")
    institution = {
        "chunk_id": "institution", "title": "About Us", "h2": "Vision",
        "relative_path": "data/academics/about_us.md", "authorization": ["public"],
        "text": "Build a knowledge-led society.", "start_line": 19, "end_line": 19,
        "url": "https://example.test/about",
    }
    sports = {
        **institution, "chunk_id": "sports", "title": "Sports Complex",
        "relative_path": "data/infrastructure/sports_complex.md",
        "text": "Develop motor skills and an active lifestyle.",
        "url": "https://example.test/sports",
    }
    metadata = tmp_path / "metadata.json"
    metadata.write_text(json.dumps([sports, institution]), encoding="utf-8")
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(bm25=BM25Retriever(str(metadata)))
    pipeline.entity_retriever = None
    pipeline.chunk_by_coordinate = {}
    pipeline.builder = ContextBuilder()
    pipeline.planner = NS(plan=lambda *args: {"entities": {}, "retrieval_intent": "general"})
    pipeline.reranker = NS(rerank=lambda **kwargs: list(reversed(kwargs["results"])))
    pipeline._should_speculate = lambda query: False
    pipeline._retrieve_dual_path = lambda *args, **kwargs: [{"id": "sports", "metadata": sports}]

    with ContextThreadPoolExecutor(max_workers=2) as pipeline.executor:
        university_context = pipeline.get_context("What is DAU's vision?", user_role="guest")
        sports_context = pipeline.get_context("What is DAU's Sports Complex vision?", user_role="guest")

    assert university_context["sources"][0]["path"] == institution["relative_path"]
    assert university_context["sources"][0]["start_line"] == 19
    assert "knowledge-led society" in university_context["context"].split("</doc>")[0]
    assert [source["path"] for source in sports_context["sources"]] == [sports["relative_path"]]


def test_small_candidate_budget_counts_reserved_topic_hits():
    fused = [{'id': str(i)} for i in range(12)]
    assert pr.cap_candidates(fused, fused[4:], limit=3) == fused[4:7]
    assert pr.cap_candidates(fused, fused[10:], limit=3) == [fused[0], *fused[10:]]


def test_dual_path_keeps_subject_in_shortlist_with_one_vote_per_chunk():
    calls = []

    def search(query, top_k, metadata_filter, allowed_roles):
        calls.append((query, top_k))
        assert metadata_filter == {"authorization": {"$in": ["public"]}}
        assert allowed_roles == ["public"]
        if query == "renewals":
            return [
                {"id": "other", "score": 1, "metadata": {}},
                {"id": "section", "score": .95, "metadata": {"h2": "Renewals"}},
                {"id": "parent-0", "score": .8, "metadata": {}},
                {"id": "zero", "score": 0, "metadata": {}},
            ]
        return [{"id": f"parent-{i}", "score": 1, "metadata": {}} for i in range(top_k)]

    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(bm25=NS(retrieve=search), index=None)
    results = pipeline._retrieve_dual_path("DAU renewals", {}, allowed_roles=["public"])
    assert calls == [("DAU renewals", 20), ("renewals", 10)]
    ids = [hit["id"] for hit in results]
    assert ids[:4] == ["parent-0", "section", "parent-1", "other"]
    assert len(set(ids)) == len(ids) == 20
    assert "zero" not in ids

    calls.clear()
    pipeline._retrieve_dual_path("library renewals", {}, allowed_roles=["public"])
    assert calls == [("library renewals", 20)]

    calls.clear()
    pipeline._retrieve_dual_path("What does ABC stand for at DAU?", {}, allowed_roles=["public"])
    assert calls == [("What does ABC stand for at DAU?", 20)]


def test_topic_only_hits_cannot_displace_most_of_the_original_pool():
    from pipeline.retrieval.topic_query import lexical_candidates

    def search(query, top_k, **kwargs):
        rows = [{"id": f"{query}-{i}", "score": 1, "metadata": {}} for i in range(top_k)]
        if query == "transport":
            # Promoting a low-ranked original also consumes a flexible slot.
            rows[0]["id"] = "DAU transport-19"
        return rows

    hits = lexical_candidates(NS(retrieve=search), "DAU transport", metadata_filter=None,
                              allowed_roles=["public"])
    assert len(hits) == 20
    assert hits[1]["id"] == "DAU transport-19"
    assert {f"DAU transport-{i}" for i in range(17)} <= {hit["id"] for hit in hits}


@pytest.mark.parametrize(("query", "expected"), [
    ("Hostel mein garam pani milta hai kya?", "hostel hot water geysers"),
    ("MSc Physics kitne saal ka hai?", "msc physics duration years"),
    ("When is the IT401 exam?", "it401 examination"),
    ("Who is Ki Lee?", None),
])
def test_secondary_vocabulary(query, expected):
    assert topic_query(query) == expected


@pytest.mark.parametrize(("query", "terms"), [
    ("Who paid for the robotics training?", {"funded", "robotics", "course"}),
    ("Which qualifications do visiting researchers need to apply?", {"eligibility", "researchers"}),
    ("What are the rules on laboratory access?", {"policy", "laboratory", "access"}),
    ("What happened at conference number 112?", {"conference", "112th"}),
    ("Where was convocation number 23 held?", {"convocation", "23rd"}),
    ("Any alerts about bogus scholarships?", {"notice", "false", "scholarships"}),
    ("How are internship projects classified?", {"internship", "projects", "categorization"}),
])
def test_topic_relation_preserves_subject(query, terms):
    assert terms <= set(topic_query(query).split())


def test_topic_rank_rewards_complete_title_without_changing_raw_score():
    from pipeline.retrieval.topic_query import rank_topic_hits

    partial = {"metadata": {"title": "Transport fees"}, "score": 5.1}
    exact = {"metadata": {"title": "Transport policy"}, "score": 5}
    hits = [partial, exact]
    rank_topic_hits("transport policy", hits)
    assert hits == [exact, partial]
    assert exact["score"] == 5


def test_secondary_lookup_uses_indexed_word_family_only():
    bm = BM25Retriever.__new__(BM25Retriever)
    bm._word_variants = {"graduat": ["graduate", "graduates", "graduation"]}
    query = "What does the report say about graduates from CS402?"
    assert "graduation" in topic_query(query, bm).split()
    assert "cs402" in topic_query(query, bm).split()
    assert "graduates" in topic_query(query).split()
    bm._word_variants.clear()
    assert "graduates" in topic_query(query, bm).split()


def test_partial_heading_must_cover_more_than_half_the_subject():
    from pipeline.retrieval.topic_query import rank_topic_hits

    specific = {"metadata": {"title": "After hours"}, "score": 5.1}
    generic = {"metadata": {"title": "Library services"}, "score": 5}
    hits = [specific, generic]
    rank_topic_hits("library services weekend closing time", hits)
    assert hits == [specific, generic]


@pytest.mark.parametrize('q, terms', [
    ('Can I apply for MSc IT after BCom?', 'eligibility'),
    ('Can I get my money back if I cancel my seat?', 'refund'),
    ('I cannot afford my next semester', 'scholarship'),
    ('What if my CPI falls below 5?', 'probation'),
    ('Can we send campaign emails asking for votes?', 'election'),
])
def test_academic_hints_extend_only_the_search_view(monkeypatch, q, terms):
    monkeypatch.setenv('AURA_RAG_QUALITY_GUARDS', 'true')
    assert q in topic_query(q, object())
    assert terms in topic_query(q, object())
    assert terms not in (topic_query(q) or '')


@pytest.mark.parametrize('question', [
    'Who runs the ICC cricket tournament?',
    'I was sick, can I withdraw from the semester?',
    'When is admission counselling?',
    'Which seniors can help with the dance club?',
    'Who is the placement counsellor?',
])
def test_no_incident_inference_for_other_topics(question):
    from pipeline.retrieval.situation import situation
    assert situation(question) is None


@pytest.mark.parametrize("question,heading,text", [
    ("Can I put a stove in my hostel?", "Hostel Rules", "No cooking in rooms."),
    ("I was running late for my midsem", "Examination Rules", "Entry cutoff for latecomers."),
    ("What if I exit a placement after spreading a rumour?", "Placement Policy",
     "Spreading false or misleading information"),
    ("Can an election candidate give treats to voters?", "Election Code", "No parties or treats."),
    ("Who do I mail about academic leave?", "Points of Contact",
     "Nature of Concern: Semester Withdrawal & Academic Leave. Contact: office@example.org"),
    ("Can I borrow a reference book overnight?", "Library", "Reference materials stay inside RC only."),
])
def test_incident_needs_both_source_and_action(question, heading, text):
    from pipeline.retrieval.situation import situation

    matched = situation(question)
    assert matched.policy and matched.supported({"title": heading, "text": text})
    assert not matched.supported({"title": heading, "text": "Welcome to campus."})
    assert not matched.supported({"title": "UGC Proforma for Inspection", "h2": heading, "text": text})
    assert not matched.supported({"title": "News", "text": text})


@pytest.mark.parametrize("query", [
    "What did the 2025 UGC inspection say about cooking in hostels?",
    "What does the NAAC survey say about election complaints?",
    "Which warden should I mail about my hostel room?",
    "Where is the library if my hostel is noisy?",
    "Is the placement report fake?",
    "Will the hostel induction session be recorded?",
    "My roommate is harassing me with loud music. How can I report it?",
    "Which CAT score do I need for admission if I stay in a hostel?",
])
def test_policy_search_does_not_override_reports_safety_or_unrelated_requests(query):
    from pipeline.retrieval.situation import situation

    match = situation(query)
    assert not match or not match.policy
