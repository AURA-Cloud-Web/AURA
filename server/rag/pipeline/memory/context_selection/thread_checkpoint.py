"""Monotonic sequence checks for optional server-held thread checkpoints."""
from __future__ import annotations


def validate_checkpoint(*, source_user_id: str | None, source_thread_id: str | None,
                        expected_user_id: str | None, expected_thread_id: str | None,
                        sequence: int | None = None, checkpoint_sequence: int | None = None,
                        revision: int | None = None, checkpoint_revision: int | None = None) -> tuple[bool, str]:
    if not expected_user_id or not expected_thread_id:
        return False, "expected_scope_missing"
    if source_user_id != expected_user_id:
        return False, "user_scope_mismatch"
    if source_thread_id != expected_thread_id:
        return False, "thread_scope_mismatch"
    if sequence is not None and checkpoint_sequence is not None and sequence < checkpoint_sequence:
        return False, "stale_sequence"
    if revision is not None and checkpoint_revision is not None and revision < checkpoint_revision:
        return False, "stale_revision"
    return True, "scope_and_checkpoint_valid"
