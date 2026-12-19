"""Optional HMAC envelope verification for signed context snapshots."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from typing import Any


def canonical_payload(turns: list[dict[str, Any]], user_id: str, thread_id: str, sequence: int,
                      revision: int, key_id: str) -> bytes:
    payload = {"turns": turns, "user_id": user_id, "thread_id": thread_id,
               "sequence": sequence, "revision": revision, "key_id": key_id}
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_history(turns: list[dict[str, Any]], user_id: str, thread_id: str, sequence: int,
                 revision: int, key: bytes | str | None = None, key_id: str | None = None) -> str:
    secret = key if key is not None else os.getenv("AURA_CONTEXT_SIGNING_KEY", "")
    secret_bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
    if not secret_bytes:
        raise ValueError("AURA_CONTEXT_SIGNING_KEY is required to sign context")
    resolved_key_id = key_id or os.getenv("AURA_CONTEXT_SIGNING_KEY_ID", "default")
    return hmac.new(secret_bytes, canonical_payload(turns, user_id, thread_id, sequence, revision, resolved_key_id), hashlib.sha256).hexdigest()


def verify_history(envelope: dict[str, Any], *, user_id: str, thread_id: str,
                   key: bytes | str | None = None) -> tuple[bool, str]:
    secret = key if key is not None else os.getenv("AURA_CONTEXT_SIGNING_KEY", "")
    secret_bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
    if not secret_bytes:
        return False, "signing_key_unavailable"
    required = {"turns", "user_id", "thread_id", "sequence", "revision", "key_id", "signature"}
    if not isinstance(envelope, dict) or not required.issubset(envelope):
        return False, "malformed_signature_envelope"
    if not isinstance(envelope["turns"], list):
        return False, "malformed_signature_turns"
    if envelope["user_id"] != user_id or envelope["thread_id"] != thread_id:
        return False, "signature_scope_mismatch"
    expected_key_id = os.getenv("AURA_CONTEXT_SIGNING_KEY_ID", "default")
    if envelope["key_id"] != expected_key_id:
        return False, "key_id_mismatch"
    if not isinstance(envelope["sequence"], int) or envelope["sequence"] < 0 or not isinstance(envelope["revision"], int) or envelope["revision"] < 0:
        return False, "invalid_sequence_or_revision"
    expected = sign_history(envelope["turns"], user_id, thread_id, envelope["sequence"], envelope["revision"], secret_bytes, envelope["key_id"])
    return hmac.compare_digest(str(envelope["signature"]), expected), "valid" if hmac.compare_digest(str(envelope["signature"]), expected) else "signature_mismatch"


def sign_summary(summary: str, user_id: str, thread_id: str, sequence: int, revision: int,
                 key: bytes | str | None = None, key_id: str | None = None) -> str:
    return sign_history([{"role": "summary", "content": summary}], user_id, thread_id,
                        sequence, revision, key, key_id)


def verify_summary(envelope: dict[str, Any], *, user_id: str, thread_id: str,
                   key: bytes | str | None = None) -> tuple[bool, str]:
    if not isinstance(envelope, dict) or not isinstance(envelope.get("summary"), str):
        return False, "malformed_summary_envelope"
    turns = [{"role": "summary", "content": envelope["summary"]}]
    history_envelope = {**envelope, "turns": turns}
    return verify_history(history_envelope, user_id=user_id, thread_id=thread_id, key=key)
