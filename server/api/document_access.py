"""Authorization shared by raw source downloads and retrieval metadata."""
from fastapi import HTTPException

from api.request_context import AcademicScopeResolver
from access_control import resolve_effective_role
from pipeline.ingestion.chunking.parser import extract_frontmatter
from pipeline.ingestion.chunking.metadata_extractors import extract_academic_applicability
from pipeline.retrieval.rbac import get_allowed_roles


def require_document_access(identity, path, content: str) -> None:
    try:
        metadata, body = extract_frontmatter(content)
    except Exception as exc:
        raise HTTPException(status_code=403, detail="Document access denied") from exc

    authorization = metadata.get("authorization", metadata.get("authorisation"))
    if isinstance(authorization, str):
        authorization = [authorization]
    if not isinstance(authorization, list) or not authorization or not all(
        isinstance(role, str) for role in authorization
    ):
        raise HTTPException(status_code=403, detail="Document access denied")

    required_roles = {"public" if role == "guest" else role for role in authorization}
    effective_role = resolve_effective_role(identity)
    if not required_roles.intersection(get_allowed_roles(effective_role)):
        raise HTTPException(status_code=403, detail="Document access denied")

    if identity.role == "student" and "public" not in required_roles:
        applicability = extract_academic_applicability(metadata, path, body)
        if applicability.get("applicability_scope") == "global":
            return
        context = AcademicScopeResolver().resolve(identity, effective_role)
        if context.academic_scope is None or not context.academic_scope.document_is_eligible(applicability):
            raise HTTPException(status_code=403, detail="Document access denied")
