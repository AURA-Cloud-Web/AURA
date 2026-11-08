"""Import an existing frontend JSON store without deleting or rewriting it."""
import argparse
import json
from pathlib import Path
from pydantic import ValidationError

from api.routes.history_routes import HistorySnapshot
from db import chat_history


def run(chats: Path, sync_meta: Path | None = None) -> tuple[int, int]:
    records = json.loads(chats.read_text(encoding="utf-8"))
    metadata = json.loads(sync_meta.read_text(encoding="utf-8")) if sync_meta else {}
    if not isinstance(records, dict) or not isinstance(metadata, dict):
        raise ValueError("History exports must be JSON objects")
    # Validate the entire export before writing any account.
    snapshots = []
    for email, threads in records.items():
        if not isinstance(email, str) or "@" not in email:
            raise ValueError("Invalid account key in history export")
        try:
            snapshot = HistorySnapshot.model_validate({
                "threads": threads[:10], "clientSyncAt": metadata.get(email, 0),
            })
        except (ValidationError, TypeError):
            raise ValueError("Invalid history snapshot in export") from None
        snapshots.append((email, snapshot))
    imported = 0
    for email, snapshot in snapshots:
        imported += chat_history.save(
            email, [t.model_dump(exclude_none=True) for t in snapshot.threads], snapshot.clientSyncAt,
        )
    return imported, len(snapshots) - imported


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chats", type=Path)
    parser.add_argument("--sync-meta", type=Path)
    args = parser.parse_args()
    imported, stale = run(args.chats, args.sync_meta)
    print(f"Imported {imported} accounts; kept {stale} newer snapshots. Source files unchanged.")
