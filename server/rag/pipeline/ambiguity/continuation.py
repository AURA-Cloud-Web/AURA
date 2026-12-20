"""Stage 11.7b: Stateful Clarification Continuation Interpreter.

Handles user replies to an active PendingClarification:
- Option index / ordinal ("1", "option 2", "first", "second", "the second one")
- Exact option label / canonical ID / alias match
- "both" / "all" -> RESOLVED_MULTIPLE
- "neither" / "none of these" -> NEITHER_RECLARIFY
- "cancel" / "never mind" -> CANCELLED
- Explicit correction ("actually I meant IT314") -> CORRECTION_RE_EVALUATE
- Unrelated new question -> SUPERSEDED_TOPIC_CHANGE (never hijacks a new topic!)
- Server-side auth/role revalidation -> INVALIDATED_AUTH if privileges dropped
- Attempt budget guard -> ATTEMPT_LIMIT_REACHED (prevents infinite clarification loops)
- Hard boundary: NEVER confirms a calendar action from an academic clarification reply.
"""
from __future__ import annotations

import re

from .schemas import (
    AmbiguityResolutionInput,
    ClarificationOption,
    ClarificationStatus,
    ContinuationAction,
    ContinuationResult,
    PendingClarification,
)
from .state_store import (
    ClarificationReplayError,
    ClarificationVersionConflictError,
    PendingClarificationStore,
)

_CANCEL_RE = re.compile(
    r"^\s*(?:cancel|never\s*mind|forget\s+it|stop|abort|leave\s+it|skip\s+it|rehne\s+do|chhod\s+do)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_BOTH_RE = re.compile(
    r"^\s*(?:both|all(?:\s+of\s+them)?|every\s+one|dono|sab|badha|banne)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_NEITHER_RE = re.compile(
    r"^\s*(?:neither|none(?:\s+of\s+(?:these|them))?|not\s+(?:these|listed)|koi\s+nahi|ek\s+pan\s+nahi)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_CORRECTION_RE = re.compile(
    r"^\s*(?:actually|no[,\s]+|instead[,\s]+|i\s+meant|nahi[,\s]+)\s*(.+)$",
    re.IGNORECASE,
)
_OPTION_NUM_RE = re.compile(
    r"^\s*(?:option\s+|choice\s+|number\s+|#)?(?P<num>[1-9])\s*[.)]?\s*$",
    re.IGNORECASE,
)
_ORDINAL_MAP = {
    "first": 1,
    "1st": 1,
    "first one": 1,
    "the first": 1,
    "the first one": 1,
    "pehla": 1,
    "pahelu": 1,
    "second": 2,
    "2nd": 2,
    "second one": 2,
    "the second": 2,
    "the second one": 2,
    "dusra": 2,
    "biju": 2,
    "third": 3,
    "3rd": 3,
    "third one": 3,
    "the third": 3,
    "the third one": 3,
    "fourth": 4,
    "4th": 4,
    "fourth one": 4,
    "fifth": 5,
    "5th": 5,
    "fifth one": 5,
}
_NEW_QUESTION_STARTERS_RE = re.compile(
    r"^\s*(?:what|where|when|who|why|how|tell\s+me|explain|list|show|give\s+me|is\s+there|can\s+you|do\s+you)\b",
    re.IGNORECASE,
)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").strip().casefold()).strip()


def _match_option(reply: str, options: tuple[ClarificationOption, ...]) -> ClarificationOption | None:
    if not options:
        return None
    raw = (reply or "").strip()
    low = raw.lower().strip(" .!?")

    # 1. Exact option number ("1", "option 2")
    m_num = _OPTION_NUM_RE.match(raw)
    if m_num:
        idx = int(m_num.group("num"))
        for opt in options:
            if opt.index == idx:
                return opt

    # 2. Ordinal ("first", "the second one")
    if low in _ORDINAL_MAP:
        idx = _ORDINAL_MAP[low]
        for opt in options:
            if opt.index == idx:
                return opt

    # 3. Exact option_id or canonical_id or label or alias match
    r_norm = _norm(raw)
    if not r_norm:
        return None

    for opt in options:
        if r_norm == _norm(opt.option_id) or (opt.canonical_id and r_norm == _norm(opt.canonical_id)):
            return opt
        if r_norm == _norm(opt.label):
            return opt
        for al in opt.aliases:
            if r_norm == _norm(al):
                return opt

    # 4. Unambiguous substring match on label (only if exactly one option matches and reply >= 3 chars)
    if len(r_norm) >= 3:
        sub_matches = [
            opt for opt in options
            if r_norm in _norm(opt.label) or any(r_norm in _norm(al) for al in opt.aliases)
        ]
        if len(sub_matches) == 1:
            return sub_matches[0]

    return None


def _looks_like_topic_change(reply: str, pending: PendingClarification) -> bool:
    """Detect when the user moved on to an unrelated new question instead of answering the clarification."""
    text = (reply or "").strip()
    words = text.split()
    if len(words) >= 6 and (_NEW_QUESTION_STARTERS_RE.match(text) or text.endswith("?")):
        # Check whether reply shares any option tokens
        r_norm = _norm(text)
        for opt in pending.clarification_request.options:
            opt_tokens = {t for t in _norm(opt.label).split() if len(t) >= 3}
            if opt_tokens and any(t in r_norm for t in opt_tokens):
                return False
        return True
    return False


def _roles_still_authorized(pending: PendingClarification, current_roles: tuple[str, ...]) -> bool:
    """Revalidate that the user's current server-verified roles still cover the snapshot."""
    cur = set(current_roles or ("public",))
    snap = set(pending.allowed_roles_snapshot or ("public",))
    # If snapshot had elevated roles that current roles no longer have, invalidate
    return snap.issubset(cur)


def handle_pending_continuation(
    inp: AmbiguityResolutionInput,
    store: PendingClarificationStore,
) -> ContinuationResult:
    """Stage 11.7b: Check for an active PendingClarification for `(user_id, thread_id)` and interpret reply."""
    # Hard boundary: NEVER hijack or consume a pending calendar action confirmation
    if inp.has_pending_calendar_task:
        return ContinuationResult(matched_pending=False, action=ContinuationAction.NONE)

    uid = inp.authorization_scope.user_id
    tid = inp.authorization_scope.thread_id
    if not uid or not tid:
        return ContinuationResult(matched_pending=False, action=ContinuationAction.NONE)

    # First check active or recently-terminal record to detect expiry cleanly
    latest = store.get_active(uid, tid, include_terminal=True)
    if latest is None:
        return ContinuationResult(matched_pending=False, action=ContinuationAction.NONE)

    if latest.status == ClarificationStatus.EXPIRED:
        return ContinuationResult(
            matched_pending=True,
            action=ContinuationAction.EXPIRED,
            clarification_id=latest.clarification_id,
            updated_pending=latest,
            user_message="Your previous clarification prompt expired. Please restate your question.",
            reason_codes=("CLARIFICATION_EXPIRED",),
        )

    if latest.status != ClarificationStatus.PENDING:
        return ContinuationResult(matched_pending=False, action=ContinuationAction.NONE)

    pending = latest
    reply = (inp.original_query or "").strip()

    # 1. Server-side authorization revalidation before resuming
    if not _roles_still_authorized(pending, inp.authorization_scope.allowed_roles):
        try:
            inv = store.transition(
                user_id=uid,
                thread_id=tid,
                clarification_id=pending.clarification_id,
                expected_version=pending.state_version,
                new_status=ClarificationStatus.INVALIDATED,
                resolution_note="authorization_scope_changed",
            )
        except (ClarificationReplayError, ClarificationVersionConflictError):
            inv = pending
        return ContinuationResult(
            matched_pending=True,
            action=ContinuationAction.INVALIDATED_AUTH,
            clarification_id=pending.clarification_id,
            updated_pending=inv,
            user_message="Your session permissions changed since the last prompt, so I cleared the previous clarification. Please ask your question again.",
            reason_codes=("CLARIFICATION_INVALIDATED_AUTH_CHANGE",),
        )

    # 2. Cancel
    if _CANCEL_RE.match(reply):
        updated = store.transition(
            user_id=uid,
            thread_id=tid,
            clarification_id=pending.clarification_id,
            expected_version=pending.state_version,
            new_status=ClarificationStatus.CANCELLED,
            resolution_note="user_cancelled",
        )
        return ContinuationResult(
            matched_pending=True,
            action=ContinuationAction.CANCELLED,
            clarification_id=pending.clarification_id,
            updated_pending=updated,
            user_message="Okay, I've cancelled that clarification. Let me know what you'd like to ask instead.",
            reason_codes=("CLARIFICATION_CANCELLED",),
        )

    # 3. Topic change -> supersede and let the new query run cleanly!
    if _looks_like_topic_change(reply, pending):
        updated = store.transition(
            user_id=uid,
            thread_id=tid,
            clarification_id=pending.clarification_id,
            expected_version=pending.state_version,
            new_status=ClarificationStatus.SUPERSEDED,
            resolution_note="user_changed_topic",
        )
        return ContinuationResult(
            matched_pending=False,
            action=ContinuationAction.SUPERSEDED_TOPIC_CHANGE,
            clarification_id=pending.clarification_id,
            updated_pending=updated,
            reason_codes=("CLARIFICATION_SUPERSEDED_TOPIC_CHANGE",),
        )

    options = pending.clarification_request.options

    # 4. Both / all
    if _BOTH_RE.match(reply) and pending.clarification_request.allow_multiple_selection and options:
        selected = options
        updated = store.transition(
            user_id=uid,
            thread_id=tid,
            clarification_id=pending.clarification_id,
            expected_version=pending.state_version,
            new_status=ClarificationStatus.RESOLVED,
            resolved_selection=tuple(o.canonical_id or o.label for o in selected),
            resolution_note="user_selected_all",
        )
        return ContinuationResult(
            matched_pending=True,
            action=ContinuationAction.RESOLVED_MULTIPLE,
            clarification_id=pending.clarification_id,
            selected_options=selected,
            updated_pending=updated,
            reason_codes=("CLARIFICATION_RESOLVED_MULTIPLE",),
        )

    # 5. Neither / none of these
    if _NEITHER_RE.match(reply):
        if pending.attempt_count >= pending.max_attempts:
            updated = store.transition(
                user_id=uid,
                thread_id=tid,
                clarification_id=pending.clarification_id,
                expected_version=pending.state_version,
                new_status=ClarificationStatus.CANCELLED,
                resolution_note="attempt_limit_after_neither",
            )
            return ContinuationResult(
                matched_pending=True,
                action=ContinuationAction.ATTEMPT_LIMIT_REACHED,
                clarification_id=pending.clarification_id,
                updated_pending=updated,
                user_message="None of those options matched. Please ask your full question with the exact name, course code, or programme.",
                reason_codes=("CLARIFICATION_ATTEMPT_LIMIT_REACHED",),
            )
        updated = store.transition(
            user_id=uid,
            thread_id=tid,
            clarification_id=pending.clarification_id,
            expected_version=pending.state_version,
            new_status=ClarificationStatus.PENDING,
            increment_attempt=True,
            resolution_note="user_rejected_options",
        )
        return ContinuationResult(
            matched_pending=True,
            action=ContinuationAction.NEITHER_RECLARIFY,
            clarification_id=pending.clarification_id,
            updated_pending=updated,
            user_message="Got it — please type the exact name, course code, or programme you meant.",
            reason_codes=("CLARIFICATION_NEITHER_FREE_TEXT",),
        )

    # 6. Direct option match (index, ordinal, exact label/ID/alias)
    matched = _match_option(reply, options)
    if matched is not None:
        updated = store.transition(
            user_id=uid,
            thread_id=tid,
            clarification_id=pending.clarification_id,
            expected_version=pending.state_version,
            new_status=ClarificationStatus.RESOLVED,
            resolved_selection=(matched.canonical_id or matched.label,),
            resolution_note=f"selected:{matched.option_id}",
        )
        return ContinuationResult(
            matched_pending=True,
            action=ContinuationAction.RESOLVED_SINGLE,
            clarification_id=pending.clarification_id,
            selected_options=(matched,),
            updated_pending=updated,
            reason_codes=("CLARIFICATION_RESOLVED_SINGLE",),
        )

    # 7. Explicit correction ("actually I meant IT314")
    m_corr = _CORRECTION_RE.match(reply)
    if m_corr:
        corr_val = m_corr.group(1).strip(" .!?")
        updated = store.transition(
            user_id=uid,
            thread_id=tid,
            clarification_id=pending.clarification_id,
            expected_version=pending.state_version,
            new_status=ClarificationStatus.RESOLVED,
            resolved_selection=(corr_val,),
            resolution_note=f"correction:{corr_val}",
        )
        return ContinuationResult(
            matched_pending=True,
            action=ContinuationAction.CORRECTION_RE_EVALUATE,
            clarification_id=pending.clarification_id,
            free_text_value=corr_val,
            updated_pending=updated,
            reason_codes=("CLARIFICATION_CORRECTION_APPLIED",),
        )

    # 8. Short free-text answer when allow_free_text is True and no options were shown
    if pending.clarification_request.allow_free_text and not options and 1 <= len(reply.split()) <= 8:
        updated = store.transition(
            user_id=uid,
            thread_id=tid,
            clarification_id=pending.clarification_id,
            expected_version=pending.state_version,
            new_status=ClarificationStatus.RESOLVED,
            resolved_selection=(reply,),
            resolution_note="free_text_resolved",
        )
        return ContinuationResult(
            matched_pending=True,
            action=ContinuationAction.RESOLVED_SINGLE,
            clarification_id=pending.clarification_id,
            free_text_value=reply,
            updated_pending=updated,
            reason_codes=("CLARIFICATION_FREE_TEXT_RESOLVED",),
        )

    # 9. Unrecognized reply -> check attempt budget to prevent infinite clarification loops
    if pending.attempt_count >= pending.max_attempts:
        updated = store.transition(
            user_id=uid,
            thread_id=tid,
            clarification_id=pending.clarification_id,
            expected_version=pending.state_version,
            new_status=ClarificationStatus.CANCELLED,
            resolution_note="attempt_limit_reached",
        )
        return ContinuationResult(
            matched_pending=True,
            action=ContinuationAction.ATTEMPT_LIMIT_REACHED,
            clarification_id=pending.clarification_id,
            updated_pending=updated,
            user_message="I still couldn't match your selection. Please restate your complete question with the exact name or course code.",
            reason_codes=("CLARIFICATION_ATTEMPT_LIMIT_REACHED",),
        )

    updated = store.transition(
        user_id=uid,
        thread_id=tid,
        clarification_id=pending.clarification_id,
        expected_version=pending.state_version,
        new_status=ClarificationStatus.PENDING,
        increment_attempt=True,
        resolution_note="unrecognized_reply",
    )
    return ContinuationResult(
        matched_pending=True,
        action=ContinuationAction.UNRECOGNIZED_REPLY,
        clarification_id=pending.clarification_id,
        updated_pending=updated,
        user_message=f"I didn't recognize that choice. {pending.clarification_request.question}",
        reason_codes=("CLARIFICATION_UNRECOGNIZED_REPLY",),
    )
