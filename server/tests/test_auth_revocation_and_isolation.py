"""Authorization revocation, identity fail-closed checks, and guest cache/gate isolation tests."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from access_control import resolve_admin_role
from api import api as production_api
from api.auth import Identity, require_identity
from api.routes import admin_routes, chat_routes, identity_routes
from api.schemas import ChatRequest
from pipeline.aura_chat_graph import AuraChatGraph, SimpleIdentity


class TestAuthorizationRevocation:
    def test_old_admin_claim_does_not_survive_binding_revocation(self, monkeypatch):
        database = MagicMock()
        database.query.return_value = [{"binding": "admin_staff"}]
        identity = Identity("ADMIN", "admin")
        monkeypatch.setattr(admin_routes, "resolve_admin_role", lambda who: resolve_admin_role(who, database))
        assert admin_routes._require_admin(identity) is identity
        database.query.return_value = []
        with pytest.raises(HTTPException) as exc:
            admin_routes._require_admin(identity)
        assert exc.value.status_code == 403
        assert "uim.is_active = TRUE" in database.query.call_args.args[0]

    @pytest.mark.parametrize("effective_role,expected", [(None, 403), ("superadmin", 200)])
    def test_health_detail_uses_live_admin_binding(self, monkeypatch, effective_role, expected):
        monkeypatch.setattr(admin_routes, "resolve_admin_role", lambda who: effective_role)
        app = FastAPI()
        app.get("/health/detail")(production_api.health_detail)
        app.dependency_overrides[require_identity] = lambda: Identity("ADMIN", "admin")
        assert TestClient(app).get("/health/detail").status_code == expected

    @pytest.mark.parametrize("email,role", [("202301001@dau.ac.in", "student"), ("faculty@dau.ac.in", "faculty")])
    def test_disabled_identity_cannot_be_reactivated(self, monkeypatch, email, role):
        database = MagicMock()
        database.query.return_value = [{"is_active": False, "role": role}]
        monkeypatch.setattr(identity_routes, "db_conn", database)
        with pytest.raises(HTTPException) as exc:
            identity_routes.resolve_identity(email, None)
        assert exc.value.status_code == 403
        database.execute.assert_not_called()

    def test_key_setup_only_on_registration(self, monkeypatch):
        database = MagicMock()
        row = {"erp_id": "202301001", "role": "student", "is_active": True}
        database.query.side_effect = [[], [row], [row], [row]]
        monkeypatch.setattr(identity_routes, "db_conn", database)
        monkeypatch.setattr(identity_routes, "_persist_student_scope", lambda *args: None)
        email = "202301001@dau.ac.in"
        assert identity_routes._resolve_identity(email)["new_registration"] is True
        assert not identity_routes._resolve_identity(email, refresh=True).get("new_registration")
        assert not identity_routes._resolve_identity(email).get("new_registration")

    def test_disable_racing_with_first_login_is_not_overwritten(self, monkeypatch):
        database = MagicMock()
        database.query.side_effect = [[], [{"is_active": False}]]
        monkeypatch.setattr(identity_routes, "db_conn", database)
        with pytest.raises(HTTPException) as exc:
            identity_routes.resolve_identity("202301001@dau.ac.in", None)
        assert exc.value.status_code == 403
        assert "DO NOTHING" in database.execute.call_args.args[0]

    def test_failed_registration_does_not_authenticate_an_inferred_identity(self, monkeypatch):
        database = MagicMock()
        database.query.return_value = []
        database.execute.side_effect = OSError("database unavailable")
        monkeypatch.setattr(identity_routes, "db_conn", database)
        with pytest.raises(HTTPException) as exc:
            identity_routes.resolve_identity("202301001@dau.ac.in", None)
        assert exc.value.status_code == 503


class TestGuestCacheAndGateIsolation:
    @pytest.mark.parametrize("streaming", [False, True])
    @pytest.mark.parametrize(
        "context",
        [
            {"summary": "Prior context"},
            {"userProfile": {"name": "Alice"}},
            {"studentProfile": {"branch": "ICT"}},
            {"history": [{"role": "user", "content": "Prior context"}]},
        ],
    )
    def test_personalized_guests_bypass_cache_for_reads_and_writes(self, monkeypatch, streaming, context):
        from pipeline.rate_limiter import reset_store_for_tests

        reset_store_for_tests()
        body = ChatRequest(question="What are the fees?", **context)
        identity = Identity("GUEST", "guest")
        cache = MagicMock()
        cache.get.return_value = {"answer": "Other guest answer", "sources": [{"file": "public.md"}]}
        aura = SimpleNamespace(ask=lambda **kwargs: {"answer": "This guest answer", "sources": [{"file": "public.md"}]})
        memory = SimpleNamespace(
            summary_max_tokens=400,
            prepare=lambda summary, history: SimpleNamespace(
                summary=summary or "",
                history=history,
                summary_changed=False,
                folded_turns=0,
                should_fork=False,
            ),
        )
        monkeypatch.setattr(
            chat_routes,
            "_resolve_request",
            lambda *args: ([turn.model_dump() for turn in body.history or []], None, None, identity.erp_id, 3, None),
        )
        monkeypatch.setattr(chat_routes, "get_response_cache", lambda: cache)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: aura)
        monkeypatch.setattr(chat_routes, "get_conversation_memory", lambda: memory)
        monkeypatch.setattr(
            chat_routes,
            "get_user_memory_store",
            lambda: SimpleNamespace(get=lambda *args, **kwargs: "", merge=lambda *args, **kwargs: None),
        )
        monkeypatch.setattr(chat_routes, "record_query_trace_async", lambda **kwargs: None)

        async def run():
            monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(1))
            if streaming:
                response = await chat_routes.chat_stream(None, body, identity)
                events = [event async for event in response.body_iterator]
                assert "This guest answer" in "".join(events)
            else:
                response = await chat_routes.chat(None, body, identity)
                assert response["answer"] == "This guest answer"

        asyncio.run(run())
        cache.get.assert_not_called()
        cache.set.assert_not_called()

    def test_context_free_guest_requests_still_share_cache(self):
        assert chat_routes._is_shared_cache_request(ChatRequest(question="Fees?"), Identity("GUEST", "guest"))
        assert not chat_routes._is_shared_cache_request(ChatRequest(question="Fees?"), Identity("S1", "student"))

    def test_guest_timetable_query_gets_signin_prompt_not_academic_office(self):
        fake = SimpleNamespace(timetable_agent=SimpleNamespace(run=lambda **_k: {}))
        out = AuraChatGraph._n_personal_tools(
            fake,
            {
                "query": "What is my timetable today?",
                "identity": SimpleIdentity({"role": "guest", "erp_id": "GUEST1"}),
                "history": [],
            },
        )
        assert out["result"]["failure_stage"] == "guest_gate"
        assert "@dau.ac.in" in out["result"]["answer"]
        assert "Academic Office" not in out["result"]["answer"]
