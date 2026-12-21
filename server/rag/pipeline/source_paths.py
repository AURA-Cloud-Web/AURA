"""Exact redirects for citations and evaluation snapshots predating a source move."""
from functools import lru_cache
import json
from pathlib import Path


@lru_cache(maxsize=1)
def source_moves() -> dict[str, str]:
    groups = json.loads(Path(__file__).with_name("source_moves.json").read_text(encoding="utf-8"))
    return {
        f"{group['previous']}/{name}": f"{group['current']}/{name}"
        for group in groups for name in group["files"]
    }


def current_source_path(path: str) -> str:
    prefix = "data/" if path.startswith("data/") else ""
    relative = path.removeprefix(prefix)
    return prefix + source_moves().get(relative, relative)


def snapshot_paths(indexed: set[str]) -> dict[str, str]:
    """Translate evaluation labels only when running against a pre-move snapshot."""
    return {
        "data/" + new: "data/" + old for old, new in source_moves().items()
        if "data/" + new not in indexed and "data/" + old in indexed
    }
