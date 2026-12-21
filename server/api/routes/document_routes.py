# Shared /documents/{doc_path:path} citation source viewer router.
from pathlib import Path
import sys

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from api.auth import Identity, require_identity
from pipeline.source_paths import current_source_path

router = APIRouter(tags=["documents"])
DATA_ROOT = (Path(__file__).resolve().parents[3] / "data").resolve()


def _data_root() -> Path:
    api_mod = sys.modules.get("api.api")
    if api_mod is not None and hasattr(api_mod, "DATA_ROOT"):
        return Path(api_mod.DATA_ROOT).resolve()
    return DATA_ROOT


@router.get("/documents/{doc_path:path}")
async def get_document(
    doc_path: str,
    identity: Identity = Depends(require_identity),
):
    normalised = doc_path[len("data/"):] if doc_path.startswith("data/") else doc_path

    if normalised.startswith("campus_pulse/"):
        from pipeline.campus_pulse import enabled
        from pipeline.campus_pulse.retriever import source_document
        if not enabled() or not normalised.endswith(".md"):
            raise HTTPException(404, "Document not found")
        try:
            content = await run_in_threadpool(source_document, normalised, identity.role == "student")
        except ValueError:
            raise HTTPException(404, "Document not found")
        return {"path": normalised, "content": content, "total_lines": content.count("\n") + 1}

    root = _data_root()
    normalised = current_source_path(normalised)
    candidate = (root / normalised).resolve()
    if root not in candidate.parents and candidate != root:
        raise HTTPException(status_code=400, detail="Invalid document path")

    if candidate.suffix.lower() != ".md":
        raise HTTPException(status_code=400, detail="Only markdown sources can be viewed")

    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="Document not found")

    try:
        content = candidate.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=500, detail="Could not read document") from exc

    from api.document_access import require_document_access
    await run_in_threadpool(require_document_access, identity, candidate, content)

    return {
        "path": normalised,
        "content": content,
        "total_lines": content.count("\n") + 1,
    }
