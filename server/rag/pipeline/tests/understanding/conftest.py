"""Shared fixtures for Nodes 7-10 Unified Semantic Query Understanding tests."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from pipeline.inference_router import InferenceRouter
from pipeline.understanding.engine import QueryUnderstandingEngine
from pipeline.understanding.node10_entities.candidate_lookup import (
    AuthorizedEntityIndex,
    EntityRecord,
)
from pipeline.understanding.semantic_analyzer import SemanticAnalyzer
from pipeline.understanding.semantic_schemas import UnderstandingInput
from pipeline.understanding.upstream_adapter import build_understanding_input


def build_synthetic_index() -> AuthorizedEntityIndex:
    """Deterministic in-memory AuthorizedEntityIndex mirroring AURA's real corpus."""
    records = [
        # Courses (including multi-offering IT227 and ambiguous ML courses)
        EntityRecord(
            canonical_id="IT227",
            entity_type="COURSE",
            canonical_name="IT227",
            aliases=("IT227", "Computer Networks", "CN"),
            authorization_scope=("public", "student", "faculty"),
            metadata={
                "course_code": "IT227",
                "course_names": ["Computer Networks"],
                "offering_count": 2,
                "has_multiple_offerings": True,
                "instructors": ["Amit Mankodi", "Shruti Bhilare"],
                "academic_years": ["2025-26", "2026-27"],
            },
        ),
        EntityRecord(
            canonical_id="IT227:2025-26:Autumn 2025-26:amit_mankodi",
            entity_type="COURSE_OFFERING",
            canonical_name="IT227 (Amit Mankodi / Autumn 2025-26 / 2025-26)",
            aliases=("IT227", "IT227 Amit Mankodi 2025-26"),
            authorization_scope=("public", "student", "faculty"),
            temporal_scope="2025-26",
            metadata={
                "course_code": "IT227",
                "instructor": "Amit Mankodi",
                "academic_year": "2025-26",
                "semester": "Autumn 2025-26",
            },
        ),
        EntityRecord(
            canonical_id="IT227:2026-27:Autumn 2026-27:shruti_bhilare",
            entity_type="COURSE_OFFERING",
            canonical_name="IT227 (Shruti Bhilare / Autumn 2026-27 / 2026-27)",
            aliases=("IT227", "IT227 Shruti Bhilare 2026-27"),
            authorization_scope=("public", "student", "faculty"),
            temporal_scope="2026-27",
            metadata={
                "course_code": "IT227",
                "instructor": "Shruti Bhilare",
                "academic_year": "2026-27",
                "semester": "Autumn 2026-27",
            },
        ),
        EntityRecord(
            canonical_id="CS301",
            entity_type="COURSE",
            canonical_name="CS301",
            aliases=("CS301", "Machine Learning"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"course_code": "CS301", "course_names": ["Machine Learning"], "offering_count": 1},
        ),
        EntityRecord(
            canonical_id="IT410",
            entity_type="COURSE",
            canonical_name="IT410",
            aliases=("IT410", "Machine Learning Systems", "MLS"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"course_code": "IT410", "course_names": ["Machine Learning Systems"], "offering_count": 1},
        ),
        EntityRecord(
            canonical_id="SC107",
            entity_type="COURSE",
            canonical_name="SC107",
            aliases=("SC107", "Calculus"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"course_code": "SC107", "course_names": ["Calculus"], "offering_count": 1},
        ),
        # Faculty
        EntityRecord(
            canonical_id="faculty:amit_mankodi",
            entity_type="FACULTY",
            canonical_name="Amit Mankodi",
            aliases=("Prof Amit Mankodi", "Professor Amit Mankodi", "Dr Amit Mankodi", "Prof. Mankodi"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT"},
        ),
        EntityRecord(
            canonical_id="faculty:shruti_bhilare",
            entity_type="FACULTY",
            canonical_name="Shruti Bhilare",
            aliases=("Prof Shruti Bhilare", "Professor Shruti Bhilare", "Dr Shruti Bhilare", "Prof. Bhilare"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT"},
        ),
        EntityRecord(
            canonical_id="faculty:maniklal_das",
            entity_type="FACULTY",
            canonical_name="Maniklal Das",
            aliases=("Prof Maniklal Das", "Professor Maniklal Das", "Dr Maniklal Das", "MLD"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT"},
        ),
        EntityRecord(
            canonical_id="faculty:anish_mathuria",
            entity_type="FACULTY",
            canonical_name="Anish Mathuria",
            aliases=("Prof Anish Mathuria", "Professor Anish Mathuria", "Dr Anish Mathuria"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"department": "ICT"},
        ),
        # Programmes & Specializations
        EntityRecord(
            canonical_id="prog:btech_ict",
            entity_type="PROGRAMME",
            canonical_name="B.Tech ICT",
            aliases=("B.Tech ICT", "BTech ICT", "B.Tech in ICT"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"degree_level": "UG"},
        ),
        EntityRecord(
            canonical_id="prog:btech_ict_cs",
            entity_type="PROGRAMME",
            canonical_name="B.Tech ICT-CS",
            aliases=("B.Tech ICT-CS", "ICT-CS", "ICT with Minor in CS"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"degree_level": "UG"},
        ),
        EntityRecord(
            canonical_id="prog:btech_mnc",
            entity_type="PROGRAMME",
            canonical_name="B.Tech MnC",
            aliases=("B.Tech MnC", "MnC", "Mathematics and Computing"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"degree_level": "UG"},
        ),
        EntityRecord(
            canonical_id="prog:mtech_ict",
            entity_type="PROGRAMME",
            canonical_name="M.Tech ICT",
            aliases=("M.Tech ICT", "M.Tech", "MTech"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"degree_level": "PG"},
        ),
        EntityRecord(
            canonical_id="prog:msc_it",
            entity_type="PROGRAMME",
            canonical_name="M.Sc IT",
            aliases=("M.Sc IT", "MSc IT"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"degree_level": "PG"},
        ),
        # Events, Policies, Research Areas
        EntityRecord(
            canonical_id="event:synapse_2026",
            entity_type="EVENT",
            canonical_name="Synapse 2026",
            aliases=("Synapse", "Synapse 2026"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"event_name": "Synapse 2026"},
        ),
        EntityRecord(
            canonical_id="policy:attendance_2024",
            entity_type="POLICY",
            canonical_name="Attendance Policy 2024",
            aliases=("Attendance Policy", "Attendance Policy 2024"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"document_year": "2024"},
        ),
        EntityRecord(
            canonical_id="policy:hostel_2025",
            entity_type="POLICY",
            canonical_name="Hostel Policy 2025",
            aliases=("Hostel Policy", "Hostel Rules", "Hostel Policy 2025"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"document_year": "2025"},
        ),
        EntityRecord(
            canonical_id="research:cybersecurity",
            entity_type="RESEARCH_AREA",
            canonical_name="Cybersecurity",
            aliases=("Cybersecurity", "Information Security", "Network Security"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"research_domain": "Cybersecurity"},
        ),
        EntityRecord(
            canonical_id="research:vlsi",
            entity_type="RESEARCH_AREA",
            canonical_name="VLSI",
            aliases=("VLSI", "VLSI Design"),
            authorization_scope=("public", "student", "faculty"),
            metadata={"research_domain": "VLSI"},
        ),
        # Restricted entities for strict RBAC boundary testing
        EntityRecord(
            canonical_id="policy:faculty_promotion_2026",
            entity_type="POLICY",
            canonical_name="Faculty Promotion Policy 2026",
            aliases=("Faculty Promotion Policy", "Faculty Promotion Policy 2026", "FPP2026"),
            authorization_scope=("faculty", "dean_academic", "superadmin"),
            metadata={"secret_marker": "FACULTY_ONLY_MARKER"},
        ),
        EntityRecord(
            canonical_id="policy:student_stipend_internal",
            entity_type="POLICY",
            canonical_name="Student Internal Stipend Circular",
            aliases=("Student Internal Stipend Circular", "Stipend Circular"),
            authorization_scope=("student", "superadmin"),
            metadata={},
        ),
        EntityRecord(
            canonical_id="committee:dean_review_board",
            entity_type="ADMINISTRATIVE_UNIT",
            canonical_name="Dean Academic Review Board",
            aliases=("Dean Academic Review Board", "DARB"),
            authorization_scope=("dean_academic", "superadmin"),
            metadata={"secret_marker": "DEAN_ONLY_MARKER"},
        ),
        EntityRecord(
            canonical_id="admin:superadmin_audit_vault",
            entity_type="POLICY",
            canonical_name="Superadmin Audit Vault",
            aliases=("Superadmin Audit Vault", "SAV"),
            authorization_scope=("superadmin",),
            metadata={"secret_marker": "SUPERADMIN_ONLY_MARKER"},
        ),
    ]
    return AuthorizedEntityIndex.from_records(records)


class FakeRouterHarness:
    """Monkeypatches InferenceRouter.call_with_rotation for deterministic LLM tests."""

    def __init__(
        self,
        response: dict[str, Any] | str | Callable[..., str] | None = None,
        *,
        exc: BaseException | None = None,
    ):
        self.response = response
        self.exc = exc
        self.calls: list[dict[str, Any]] = []

    def call_with_rotation(self, fn, **kwargs):
        self.calls.append({"kwargs": kwargs})
        if self.exc is not None:
            raise self.exc
        if callable(self.response):
            content = self.response(fn, kwargs)
        elif isinstance(self.response, str):
            content = self.response
        else:
            content = json.dumps(self.response or {})
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=60),
        )


@pytest.fixture
def synthetic_index() -> AuthorizedEntityIndex:
    return build_synthetic_index()


@pytest.fixture
def make_input():
    def _factory(query: str, **kwargs: Any) -> UnderstandingInput:
        return build_understanding_input(query, **kwargs)

    return _factory


@pytest.fixture
def make_engine(synthetic_index: AuthorizedEntityIndex, monkeypatch: pytest.MonkeyPatch):
    def _factory(
        response: dict[str, Any] | str | Callable[..., str] | None = None,
        *,
        exc: BaseException | None = None,
        index: AuthorizedEntityIndex | None = None,
        decomposition_limits: Any = None,
    ) -> tuple[QueryUnderstandingEngine, FakeRouterHarness]:
        harness = FakeRouterHarness(response=response, exc=exc)
        monkeypatch.setattr(InferenceRouter, "call_with_rotation", staticmethod(harness.call_with_rotation))
        monkeypatch.setattr(InferenceRouter, "model_name", staticmethod(lambda: "fake-model"))
        analyzer = SemanticAnalyzer(model="fake-model")
        engine = QueryUnderstandingEngine(
            entity_index=index if index is not None else synthetic_index,
            semantic_analyzer=analyzer,
            decomposition_limits=decomposition_limits,
        )
        return engine, harness

    return _factory
