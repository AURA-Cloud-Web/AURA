"""Persistent, fail-closed wire limits for the explicitly approved Phase 5 probe."""
import json
from contextvars import ContextVar
import threading
from datetime import datetime, timezone
from pathlib import Path

import httpx

APPROVAL = "RUN_PHASE5_FOCUSED_3_CHATS"
CHECKS = ("groq_fixed", "gemini_fixed", "groq_hosted")
HOSTS = {"groq": "api.groq.com", "gemini": "generativelanguage.googleapis.com"}
MODELS = {"groq": {"openai/gpt-oss-20b": "utility", "openai/gpt-oss-120b": "answer"},
          "gemini": {"gemini-3.1-flash-lite": "utility", "gemini-3.6-flash": "answer"}}
NETWORK_ALLOWED = ContextVar("phase5_approved_transport", default=False)


class ProbeStopped(RuntimeError):
    pass


class Ledger:
    def __init__(self, path: Path, *, approval=APPROVAL, checks=CHECKS, limits=None):
        self.path = path
        self.checks = checks
        self.lock = threading.RLock()
        self.data = json.loads(path.read_text()) if path.exists() else {
            "approval": approval, "limits": limits or {"completions": 9, "groq": 6, "gemini": 3,
                                            "embedding": 1, "rerank": 1},
            "checks": {}, "attempts": [], "halted": None,
        }
        if self.data.get("approval") != approval or (limits and self.data.get("limits") != limits):
            raise ProbeStopped("ledger_approval_mismatch")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    def begin(self, check: str, fingerprint: str) -> None:
        with self.lock:
            if check not in self.checks or self.data["halted"] or check in self.data["checks"]:
                raise ProbeStopped("check_not_authorized_or_already_started")
            if any(self.data["checks"].get(previous, {}).get("status") != "passed"
                   for previous in self.checks[:self.checks.index(check)]):
                raise ProbeStopped("previous_check_not_passed")
            previous = self.data.get("fingerprint", fingerprint)
            if previous != fingerprint:
                raise ProbeStopped("candidate_fingerprint_changed")
            self.data["fingerprint"] = fingerprint
            self.data["checks"][check] = {"status": "running", "started_utc": datetime.now(timezone.utc).isoformat()}
            self.save()

    def reserve(self, check: str, provider: str, model: str, sampling=None) -> int:
        with self.lock:
            calls = self.data["attempts"]
            expected_provider = "gemini" if check == "gemini_fixed" else "groq"
            if (self.data["halted"] or self.data["checks"].get(check, {}).get("status") != "running"
                    or provider != expected_provider or model not in MODELS[provider]):
                raise ProbeStopped("wire_not_authorized")
            if (len(calls) >= self.data["limits"]["completions"] or sum(c["check"] == check for c in calls) >= 3
                    or sum(c["provider"] == provider for c in calls) >= self.data["limits"][provider]):
                self.data["halted"] = "completion_budget_exhausted"
                self.save()
                raise ProbeStopped("completion_budget_exhausted")
            calls.append({"check": check, "provider": provider, "model": model,
                          "tier": MODELS[provider][model], "outcome": "reserved_before_dispatch",
                          "sampling": sampling or {}})
            self.save()
            return len(calls) - 1

    def outcome(self, index: int, outcome: str) -> None:
        with self.lock:
            self.data["attempts"][index]["outcome"] = outcome
            if outcome == "http_429":
                self.data["halted"] = "provider_rate_limit"
            self.save()

    def finish(self, check: str, passed: bool, reason: str) -> None:
        with self.lock:
            self.data["checks"][check].update(status="passed" if passed else "failed", reason=reason)
            if not passed:
                self.data["halted"] = self.data["halted"] or reason
            self.save()


class CompletionTransport(httpx.BaseTransport):
    def __init__(self, ledger: Ledger, check: str, provider: str, inner=None):
        self.ledger, self.check, self.provider = ledger, check, provider
        self.inner = inner if inner is not None else httpx.HTTPTransport(retries=0, trust_env=False)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if (request.method != "POST" or request.url.scheme != "https"
                or request.url.host != HOSTS[self.provider]
                or not request.url.path.endswith("/chat/completions")):
            raise ProbeStopped("unexpected_endpoint")
        payload = json.loads(request.content)
        model = payload.get("model")
        sampling = {key: payload[key] for key in ("temperature", "top_p", "max_tokens", "reasoning_effort", "stream")
                    if key in payload and isinstance(payload[key], (str, bool, int, float))}
        index = self.ledger.reserve(self.check, self.provider, model, sampling)
        token = NETWORK_ALLOWED.set(True)
        try:
            response = self.inner.handle_request(request)
        except Exception:
            self.ledger.outcome(index, "connection_or_transport_error")
            raise
        finally:
            NETWORK_ALLOWED.reset(token)
        self.ledger.outcome(index, f"http_{response.status_code}")
        return response

    def close(self) -> None:
        self.inner.close()
