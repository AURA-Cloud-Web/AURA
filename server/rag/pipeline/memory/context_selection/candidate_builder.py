"""Bound and group the current thread's eligible turn transcript."""
from __future__ import annotations

from .config import MAX_CLIENT_TURNS, MAX_INTERNAL_TURNS, MAX_TURN_CHARS
from .schemas import SelectedTurn, WithheldTurn

_BAD_ROLES = {"system", "developer", "tool", "function"}
_ERROR_PREFIXES = (
    "sorry, i encountered an error",
    "i'm sorry, i encountered an error",
    "i am sorry, i encountered an error",
    "an error occurred while processing",
    "unable to process your request",
    "something went wrong while processing",
    "i'm having trouble retrieving",
)
_UNVERIFIED = ("[personal data", "missing citations", "unverified answer")


def build_candidates(history: tuple[dict, ...], server_history: tuple[dict, ...], *, allow_server: bool,
                     thread_id: str | None, client_trust: str = "untrusted_client_hint",
                     consumer: str = "llm") -> tuple[tuple[SelectedTurn, ...], tuple[WithheldTurn, ...], set[int]]:
    turns: list[SelectedTurn] = []
    withheld: list[WithheldTurn] = []
    hidden_indices: set[int] = set()
    client_limit = max(0, len(history) - MAX_CLIENT_TURNS)
    source_items = [("client_history", history, client_trust, client_limit)]
    if allow_server:
        server_limit = max(0, len(server_history) - MAX_INTERNAL_TURNS)
        source_items.insert(0, ("server_history", server_history, "server_verified", server_limit))
    global_index = 0
    for source, items, trust, limit in source_items:
        group: list[SelectedTurn] = []
        group_unsafe: str | None = None

        def flush_group() -> None:
            nonlocal group, group_unsafe
            if group_unsafe:
                for member in group:
                    withheld.append(WithheldTurn(member.turn_index, group_unsafe, source))
                    hidden_indices.add(member.turn_index)
            else:
                turns.extend(group)
            group, group_unsafe = [], None

        for local_i, turn in enumerate(items):
            idx = global_index
            global_index += 1
            if local_i < limit:
                if isinstance(turn, dict) and turn.get("role") == "user":
                    flush_group()
                withheld.append(WithheldTurn(idx, "history_turn_limit_exceeded", source))
                hidden_indices.add(idx)
                continue
            if not isinstance(turn, dict) or turn.get("role") not in {"user", "assistant"} or not isinstance(turn.get("content"), str):
                flush_group()
                withheld.append(WithheldTurn(idx, "malformed_or_nonconversational_turn", source))
                hidden_indices.add(idx)
                continue
            if turn["role"] == "user":
                flush_group()
            content = turn["content"].strip()
            if not content:
                withheld.append(WithheldTurn(idx, "empty_turn", source))
                hidden_indices.add(idx)
                continue
            if len(content) > MAX_TURN_CHARS:
                withheld.append(WithheldTurn(idx, "turn_character_limit_exceeded", source))
                hidden_indices.add(idx)
                continue
            reason = None
            visible_to = turn.get("visible_to")
            if turn.get("restricted") or turn.get("is_restricted") or turn.get("visibility") in {"private", "restricted", "internal"}:
                reason = "restricted_content"
            elif isinstance(visible_to, (list, tuple, set)) and consumer not in visible_to:
                reason = "consumer_visibility_denied"
            elif turn.get("is_error") or content.casefold().startswith(_ERROR_PREFIXES):
                reason = "failed_exchange"
            elif turn.get("is_personal_data") or content.casefold().startswith(_UNVERIFIED):
                reason = "private_or_unverified_content"
            if reason:
                group_unsafe = reason
                withheld.append(WithheldTurn(idx, reason, source))
                hidden_indices.add(idx)
                continue
            group.append(SelectedTurn(turn["role"], content, idx, source, trust, thread_id=thread_id))
        flush_group()
    return tuple(turns), tuple(withheld), hidden_indices
