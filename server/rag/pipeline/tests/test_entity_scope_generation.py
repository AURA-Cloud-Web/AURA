"""Replay saved contexts through actual request shaping, without model calls."""
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pipeline.generation.answer_generator import AnswerGenerator
from pipeline.inference_router import InferenceRouter


@pytest.mark.parametrize('case_index', [0, 2])
@pytest.mark.parametrize('streaming', [False, True])
@pytest.mark.parametrize('unified', [False, True])
def test_scope_and_conflict_guidance_reaches_buffered_and_streamed_model(
        monkeypatch, case_index, streaming, unified):
    path = Path(__file__).resolve().parents[4] / 'reports/phase2/integration-smoke-result.json'
    record = json.loads(path.read_text(encoding='utf-8'))['records'][case_index]
    context = record['evidence']['generation_contexts'][0]['context']
    monkeypatch.setenv('AURA_UNIFIED_PLANNER', str(unified).lower())
    requests = []
    def create(**kwargs):
        requests.append(kwargs)
        if kwargs.get('stream'):
            return iter([NS(choices=[NS(delta=NS(content='A sourced answer [1].'), finish_reason='stop')])])
        return NS(choices=[NS(message=NS(content='A sourced answer [1].'), finish_reason='stop')])
    client = NS(base_url='https://inference.invalid', chat=NS(completions=NS(create=create)))
    monkeypatch.setattr(InferenceRouter, 'call_with_rotation', lambda fn, **kw: fn(client))
    generator = AnswerGenerator()
    monkeypatch.setattr(generator, '_budget_max_tokens', lambda *a, **kw: 256)
    deltas = []
    answer = generator.generate(record['question'], context, {'retrieval_intent': 'general', 'entities': {}},
                                on_delta=deltas.append if streaming else None)
    assert answer.startswith('A sourced answer')
    assert len(requests) == 1
    system = requests[0]['messages'][0]['content']
    assert ('# Entity scope and conflicting evidence' in system) is unified
    assert ('Do not ask the user to choose which source is true' in system) is unified
    assert context in requests[0]['messages'][-1]['content']


def test_cache_tracks_active_scope_prompt_without_changing_legacy(monkeypatch):
    from pipeline.generation import answer_generator
    from pipeline.memory.response_cache import _cache_version
    monkeypatch.setenv('AURA_UNIFIED_PLANNER', 'false')
    legacy = _cache_version()
    monkeypatch.setenv('AURA_UNIFIED_PLANNER', 'true')
    active = _cache_version()
    monkeypatch.setattr(answer_generator, 'ENTITY_SCOPE_ADDENDUM', answer_generator.ENTITY_SCOPE_ADDENDUM + '\nNew scope instruction')
    assert _cache_version() != active
    monkeypatch.setenv('AURA_UNIFIED_PLANNER', 'false')
    assert _cache_version() == legacy
