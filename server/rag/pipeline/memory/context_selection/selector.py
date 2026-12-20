"""Node 3: zero-LLM structural anchoring and IDF-gated context selection."""
from __future__ import annotations

from dataclasses import asdict, replace
import re
from typing import Any

from . import diagnostics
from .candidate_builder import build_candidates
from .config import IDF_ADMISSION_THRESHOLD, MAX_CLIENT_TURNS, MAX_SUMMARY_CHARS, env_float
from .conflict_detector import detect_conflicts
from .context_packer import pack_context
from .demand_estimator import estimate_demand
from .history_signing import verify_history, verify_summary
from .reference_anchors import find_anchors
from .relevance_ranker import rank_candidates
from .schemas import (ContextDemand, ContextStatus, PreferenceHint, ReferenceGap,
                      SelectedContext, SelectionRequest, SourceRecord, SummaryEntry, ScopeHint)
from .summary_selector import parse_summary, select_summary_entries
from .thread_checkpoint import validate_checkpoint
from .token_budget import effective_budget, estimate_tokens
from .validator import fail_closed, validate_output

_SCOPE_KEYS = ("programme_id", "degree_level", "admission_year", "current_semester", "branch_id")
_SCOPE_REQUEST = re.compile(r"\b(?:my|mine|current|semester|programme|program|course|curriculum|timetable|academic)\b", re.I)
_PREFERENCE_REQUEST = re.compile(r"\b(?:my preference|my preferences|what do i prefer|based on what i like|remember that i|my usual)\b", re.I)


class ContextSelectionError(ValueError):
    """Invalid owner/thread scope or malformed Node 3 input."""


def _mapping(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    try:
        return asdict(value)
    except (TypeError, ValueError):
        return {k: getattr(value, k) for k in _SCOPE_KEYS if getattr(value, k, None) is not None}


def _as_request(value: SelectionRequest | dict[str, Any]) -> SelectionRequest:
    if isinstance(value, SelectionRequest):
        return value
    if not isinstance(value, dict):
        raise ContextSelectionError("selection input must be SelectionRequest or mapping")
    fields = set(SelectionRequest.__dataclass_fields__)
    supplied = {k: v for k, v in value.items() if k in fields}
    for name in ("persistent_preferences", "server_history"):
        if supplied.get(name) is not None:
            supplied[name] = tuple(supplied[name])
        else:
            supplied[name] = ()
    if isinstance(supplied.get("history"), list):
        supplied["history"] = tuple(supplied["history"])
    query_obj = supplied.get("query")
    if not isinstance(query_obj, str) and hasattr(query_obj, "raw_query"):
        supplied.setdefault("query_constraints", tuple(asdict(x) if not isinstance(x, dict) else x
                                                          for x in getattr(query_obj, "constraints", ())))
        supplied.setdefault("query_aliases", tuple(asdict(x) if not isinstance(x, dict) else x
                                                     for x in getattr(query_obj, "aliases", ())))
        supplied["query"] = query_obj.raw_query
    for name in ("query_constraints", "query_aliases"):
        if supplied.get(name) is not None:
            supplied[name] = tuple(supplied[name])
    return SelectionRequest(**supplied)


def _base_empty(demand: ContextDemand, budget: int, *, status: ContextStatus,
                provenance: tuple[SourceRecord, ...] = (), diagnostics_: tuple[str, ...] = (),
                degraded: bool = False, estimated: int = 0) -> SelectedContext:
    return SelectedContext(status=status, demand_type=demand, source_provenance=provenance,
                           token_budget=budget, estimated_tokens=estimated,
                           degraded=degraded, diagnostics=diagnostics_)


class ContextSelector:
    def __init__(self, *, relevance_threshold: float | None = None):
        resolved = env_float("AURA_NODE3_RELEVANCE_THRESHOLD", IDF_ADMISSION_THRESHOLD) if relevance_threshold is None else relevance_threshold
        self.relevance_threshold = max(0.0, resolved)

    def select(self, request: SelectionRequest | dict[str, Any]) -> SelectedContext:
        req = _as_request(request)
        query_obj = req.query
        query = getattr(query_obj, "raw_query", query_obj)
        if not isinstance(query, str):
            raise ContextSelectionError("query must be text or a ProcessedQuery")
        constraints = req.query_constraints or tuple(asdict(x) if not isinstance(x, dict) else x
                                                      for x in getattr(query_obj, "constraints", ()))
        aliases = req.query_aliases or tuple(asdict(x) if not isinstance(x, dict) else x
                                              for x in getattr(query_obj, "aliases", ()))
        ranking_query = " ".join((query, *(str(x.get("target", "")) + " " + str(x.get("action", "")) for x in constraints),
                                  *(str(x.get("surface", "")) + " " + str(x.get("canonical", "")) for x in aliases)))
        if not isinstance(query, str) or not query.strip() or len(query) > 2_000:
            raise ContextSelectionError("query must be a non-empty string up to 2000 characters")
        if req.expected_user_id and req.expected_user_id != req.user_id:
            raise ContextSelectionError("request user scope does not match authenticated owner")
        if req.expected_thread_id and req.expected_thread_id != req.thread_id:
            raise ContextSelectionError("request thread scope does not match selected thread")
        if req.user_id is not None and len(req.user_id) > 128:
            raise ContextSelectionError("user scope identifier exceeds 128 characters")
        if req.thread_id is not None and len(req.thread_id) > 128:
            raise ContextSelectionError("thread scope identifier exceeds 128 characters")
        if not isinstance(req.available_tokens, int) or isinstance(req.available_tokens, bool):
            raise ContextSelectionError("available token budget must be an integer")
        if isinstance(req.history, (tuple, list)) and len(req.history) > MAX_CLIENT_TURNS:
            # Older turns are withheld and reported; API-facing limit remains 20.
            pass
        if isinstance(req.summary, str) and len(req.summary) > MAX_SUMMARY_CHARS:
            raise ContextSelectionError("summary exceeds 20000 characters")

        demand = estimate_demand(query)
        budget = effective_budget(demand, max(0, int(req.available_tokens)))
        provenance: list[SourceRecord] = []
        diagnostic_items: list[str] = []
        client_history = req.history
        client_trust = "untrusted_client_hint"
        client_signature = "unsigned"
        withheld_external: list = []

        # A signed envelope binds the exact transcript, user, thread, sequence,
        # and revision. Invalid signatures are rejected as context sources.
        if isinstance(req.history, dict):
            envelope = req.history
            turns = envelope.get("turns", [])
            size_ok = isinstance(turns, list) and len(turns) <= MAX_CLIENT_TURNS and all(
                isinstance(t, dict) and isinstance(t.get("content"), str) and len(t["content"]) <= 20_000 for t in turns
            )
            valid, signature_status = (verify_history(envelope, user_id=req.user_id or "", thread_id=req.thread_id or "")
                                       if size_ok else (False, "signed_history_limit_exceeded"))
            if valid and req.client_checkpoint_sequence is not None and envelope.get("sequence", -1) < req.client_checkpoint_sequence:
                valid, signature_status = False, "stale_signed_history_sequence"
            if valid:
                client_history = tuple(turns)
                client_trust = "authenticated_client_context"
                client_signature = "valid"
            else:
                client_history = ()
                diagnostic_items.append(f"signed_history_rejected:{signature_status}")
                withheld_external.extend(envelope.get("turns", []))
                client_signature = signature_status
        elif not isinstance(req.history, (tuple, list)):
            raise ContextSelectionError("history must be a list of turns or signed envelope")
        provenance.append(SourceRecord("client_history", client_trust, req.user_id, req.thread_id, client_signature))

        if req.summary is not None and not isinstance(req.summary, str):
            raise ContextSelectionError("summary must be text")
        summary_text = req.summary if isinstance(req.summary, str) else ""
        summary_trust = "untrusted_client_summary"
        if req.summary_envelope is not None:
            if not isinstance(req.summary_envelope, dict) or len(str(req.summary_envelope.get("summary", ""))) > MAX_SUMMARY_CHARS:
                valid_summary, summary_signature_status = False, "summary_limit_exceeded_or_malformed"
            else:
                valid_summary, summary_signature_status = verify_summary(
                    req.summary_envelope, user_id=req.user_id or "", thread_id=req.thread_id or "")
            if valid_summary:
                summary_text = req.summary_envelope["summary"]
                summary_trust = "authenticated_client_summary"
            else:
                summary_text = ""
                diagnostic_items.append(f"signed_summary_rejected:{summary_signature_status}")
        if len(summary_text) > MAX_SUMMARY_CHARS:
            raise ContextSelectionError("summary exceeds 20000 characters")

        server_ok, server_reason = validate_checkpoint(
            source_user_id=req.server_history_user_id,
            source_thread_id=req.server_history_thread_id,
            expected_user_id=req.expected_user_id or req.user_id,
            expected_thread_id=req.expected_thread_id or req.thread_id,
            sequence=req.server_history_sequence,
            checkpoint_sequence=req.server_checkpoint_sequence,
            revision=req.server_history_revision,
            checkpoint_revision=req.server_checkpoint_revision,
        )
        allow_server = bool(req.server_history and req.server_history_server_held and server_ok)
        server_records = req.server_history if allow_server else ()
        if req.server_history and not allow_server:
            diagnostic_items.append(f"server_history_rejected:{server_reason}")
        if allow_server:
            provenance.append(SourceRecord("server_history", "server_verified", req.server_history_user_id,
                                           req.server_history_thread_id, "server_checkpoint_valid"))
        if summary_text:
            provenance.append(SourceRecord("client_summary", summary_trust, req.user_id, req.thread_id,
                                           "valid" if summary_trust.startswith("authenticated") else "unsigned"))

        turns, withheld, withheld_indices = build_candidates(
            tuple(client_history), tuple(server_records), allow_server=allow_server,
            thread_id=req.thread_id, client_trust=client_trust, consumer=req.consumer,
        )
        if withheld_external:
            # Never expose rejected signed payload contents; retain only counts.
            from .schemas import WithheldTurn
            withheld = (*withheld, *(WithheldTurn(-1 - i, "signature_verification_failed", "signed_client_history")
                                     for i, _ in enumerate(withheld_external)))
            withheld_indices.update(-1 - i for i in range(len(withheld_external)))
        if withheld:
            diagnostic_items.extend(sorted({f"withheld:{item.reason}" for item in withheld}))
        summary_entries = parse_summary(summary_text, trust=summary_trust)
        eligible_scope = _mapping(req.academic_scope) if req.academic_scope_server_verified else {}
        if req.academic_scope and not req.academic_scope_server_verified:
            diagnostic_items.append("unverified_academic_scope_ignored")
        scope_hints = tuple(ScopeHint(k, str(eligible_scope[k])) for k in _SCOPE_KEYS
                            if _SCOPE_REQUEST.search(query) and k in eligible_scope and eligible_scope[k] not in (None, ""))
        prefs = tuple(PreferenceHint(str(item["text"]), "server_preferences", "server_verified")
                      for item in req.persistent_preferences
                      if _PREFERENCE_REQUEST.search(query) and isinstance(item, dict) and item.get("server_verified") is True
                      and isinstance(item.get("text"), str) and item["text"].strip())
        if scope_hints:
            provenance.append(SourceRecord("academic_scope", "server_verified", req.user_id, req.thread_id))
        if prefs:
            provenance.append(SourceRecord("persistent_preferences", "server_verified", req.user_id, req.thread_id))

        preference_entries = tuple(SummaryEntry(p.text, len(summary_entries) + i, p.source, p.trust)
                                   for i, p in enumerate(prefs))
        all_summary_candidates = (*summary_entries, *preference_entries)

        selected_summary = select_summary_entries(ranking_query, all_summary_candidates, self.relevance_threshold)
        conflicts = detect_conflicts(query, turns, selected_summary)
        superseded_text = {c.older_evidence for c in conflicts if c.resolution == "summary_entry_superseded"}
        if superseded_text:
            selected_summary = tuple(entry for entry in selected_summary if entry.text not in superseded_text)
        anchors, reference_gaps, required_turns, required_entries = find_anchors(
            query, demand, turns, all_summary_candidates, withheld_indices,
        )
        # Explicit preference queries authorize using only the server-verified
        # preference records already admitted by the request filter.
        required_entries.update(entry.entry_index for entry in preference_entries)
        present_summary_indices = {entry.entry_index for entry in selected_summary}
        required_summary_entries = tuple(entry for entry in all_summary_candidates
                                         if entry.entry_index in required_entries and entry.entry_index not in present_summary_indices)
        selected_summary = (*selected_summary, *required_summary_entries)
        ranked = rank_candidates(ranking_query, turns, threshold=self.relevance_threshold)
        scores = {candidate.turn_index: score for score, candidate in ranked}
        required_scores = {index: 1.0 for index in required_turns}
        scores.update(required_scores)
        summary_scores = selected_summary
        min_tokens = estimate_tokens({"query": query, "academic_scope": [asdict(x) for x in scope_hints], "context": []})
        if min_tokens > budget:
            scope_hints = ()
            min_tokens = estimate_tokens({"query": query, "academic_scope": [], "context": []})
        selected_turns, selected_entries, budget_gaps, estimated, budget_overflow = pack_context(
            turns, summary_scores, required_turns=required_turns, required_entries=required_entries,
            scores=scores, budget=budget,
            minimum_tokens=min_tokens,
            entry_scores={entry.entry_index: 0.25 for entry in summary_scores},
        )
        selected_prefs = tuple(PreferenceHint(entry.text, entry.source, entry.trust)
                               for entry in selected_entries if entry.source == "server_preferences")
        selected_entries = tuple(entry for entry in selected_entries if entry.source != "server_preferences")
        all_gaps = (*reference_gaps, *budget_gaps)
        if conflicts:
            diagnostic_items.append("context_conflict_detected")

        required_untrusted = any(t.turn_index in required_turns and t.trust == "untrusted_client_hint" for t in turns)
        any_unverified_context = any(t.trust == "untrusted_client_hint" for t in selected_turns) or any(
            entry.trust == "untrusted_client_summary" for entry in selected_entries)
        if any(g.anchor == "minimum_context_envelope" for g in all_gaps):
            status = ContextStatus.BUDGET_EXCEEDED
        elif any(a.status in {"missing", "withheld"} for a in anchors):
            status = ContextStatus.UNRESOLVED
        elif all_gaps or any(c.resolution == "unresolved" for c in conflicts) or required_untrusted or any_unverified_context:
            status = ContextStatus.PARTIAL
        else:
            status = ContextStatus.OK

        result = SelectedContext(
            status=status, demand_type=demand, selected_turns=selected_turns,
            summary_entries=selected_entries, required_anchors=anchors,
            withheld_turns=tuple(withheld), academic_scope=scope_hints,
            preference_hints=selected_prefs, source_provenance=tuple(provenance),
            conflicts=conflicts, unresolved_references=tuple(all_gaps),
            estimated_tokens=estimated, actual_tokens=None, token_budget=budget,
            degraded=False, diagnostics=tuple(sorted(set(diagnostic_items))),
            conversation=turns,
            conversation_summary=tuple(e for e in summary_entries if e.text not in superseded_text),
        )
        allowed_indices = {t.turn_index for t in turns}
        allowed_summary_indices = {s.entry_index for s in all_summary_candidates}
        valid, errors = validate_output(result, allowed_indices=allowed_indices,
                                        allowed_summary_indices=allowed_summary_indices,
                                        expected_thread_id=req.thread_id)
        if not valid:
            result = fail_closed(result, errors)
        try:
            diagnostics.record(result.status.value, len(result.selected_turns), result.estimated_tokens, result.diagnostics)
        except Exception:
            # Telemetry is deliberately outside the trust and selection path.
            pass
        return result


def select_context(request: SelectionRequest | dict[str, Any]) -> SelectedContext:
    """Convenience API for the deterministic Node 3 selector."""
    try:
        return ContextSelector().select(request)
    except ContextSelectionError:
        raise
    except Exception as exc:
        query = request.query if isinstance(request, SelectionRequest) else (request.get("query", "") if isinstance(request, dict) else "")
        query = getattr(query, "raw_query", query)
        query = query if isinstance(query, str) else ""
        demand = estimate_demand(query)
        return _base_empty(demand, 0, status=ContextStatus.DEGRADED, degraded=True,
                           diagnostics_=(f"selector_failure:{type(exc).__name__}", "validated_empty_fallback"))
