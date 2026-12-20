"""Trust labels for request channels; content is never promoted to verified data."""
from .schemas import InputEnvelope, SourceRecord


def source_records(envelope: InputEnvelope) -> tuple[SourceRecord, ...]:
    rows = [SourceRecord("current_query", "user_supplied")]
    rows.extend(SourceRecord("conversation_history", "untrusted_conversation", i, t.get("role"))
                for i, t in enumerate(envelope.history))
    if envelope.summary:
        rows.append(SourceRecord("conversation_summary", "untrusted_conversation"))
    if envelope.identity_context:
        rows.append(SourceRecord("identity_context", "server_verified"))
    if envelope.calendar_action:
        rows.append(SourceRecord("calendar_action", "unverified_client_claim"))
    return tuple(rows)
