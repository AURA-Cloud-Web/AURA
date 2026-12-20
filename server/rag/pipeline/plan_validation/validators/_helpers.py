"""Shared helpers for Node 13 validation layers."""
from __future__ import annotations

import itertools
import re
from typing import Iterable

from ..issue_codes import ISSUE_SPECS, IssueCode, RepairCategory
from ..schemas import CheckStatus, ValidationCheckResult, ValidationIssue, ValidationSeverity


_TOKEN_RE = re.compile(r"[a-zA-Z0-9\u0900-\u097F\u0A80-\u0AFF]{2,}")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
    "has", "have", "had", "what", "which", "who", "where", "when", "how", "does",
    "do", "did", "can", "could", "will", "would", "about", "into", "your", "their",
    "they", "them", "there", "here", "also", "dau", "daiict", "university", "please",
    "tell", "me", "give", "show", "get", "find", "list", "all", "of", "in", "on", "to", "at",
})


class IssueBuilder:
    """Deterministic per-run issue factory that attaches ISSUE_SPECS defaults."""

    def __init__(self) -> None:
        self._counter = itertools.count(1)

    def make(
        self,
        *,
        code: IssueCode,
        layer: str,
        message: str,
        requirement_ids: Iterable[str] = (),
        field_path: str = "",
        evidence_summary: str = "",
        severity_override: ValidationSeverity | None = None,
        blocking_override: bool | None = None,
        repairable_override: bool | None = None,
        repair_category_override: RepairCategory | None = None,
    ) -> ValidationIssue:
        spec = ISSUE_SPECS[code]
        sev = severity_override or ValidationSeverity(spec.severity)
        return ValidationIssue(
            issue_id=f"V{next(self._counter):03d}",
            code=code,
            layer=layer,
            severity=sev,
            blocking=spec.blocking if blocking_override is None else blocking_override,
            repairable=spec.repairable if repairable_override is None else repairable_override,
            suggested_repair_type=repair_category_override or spec.repair_category,
            requirement_ids=tuple(dict.fromkeys(requirement_ids)),
            field_path=field_path,
            message=message,
            evidence_summary=evidence_summary,
            is_security=spec.is_security,
            requires_clarification=spec.requires_clarification,
            requires_fallback=spec.requires_fallback,
        )


def make_check(
    *,
    check_id: str,
    layer: str,
    status: CheckStatus,
    issues: Iterable[ValidationIssue] = (),
    detail: str = "",
    latency_ms: float = 0.0,
) -> ValidationCheckResult:
    return ValidationCheckResult(
        check_id=check_id,
        layer=layer,
        status=status,
        issue_ids=tuple(i.issue_id for i in issues),
        detail=detail,
        latency_ms=round(latency_ms, 3),
    )


def content_tokens(text: str) -> frozenset[str]:
    return frozenset(
        tok for tok in _TOKEN_RE.findall((text or "").lower())
        if tok not in _STOPWORDS and len(tok) >= 2
    )


def lexical_overlap_ratio(source_text: str, target_text: str) -> float:
    src = content_tokens(source_text)
    if not src:
        return 1.0
    tgt = content_tokens(target_text)
    if not tgt:
        return 0.0
    return len(src & tgt) / len(src)
