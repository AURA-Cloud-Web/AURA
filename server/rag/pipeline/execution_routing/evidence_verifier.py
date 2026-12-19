"""Stage 17.6: Evidence Verification, AURA Academic Grounding, Conflict Detection & Claim-Evidence Graph."""

from __future__ import annotations
from pipeline.performance.profiling import profiled

import re
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .schemas import (
    ApplicabilityStatus,
    ClaimSupportStatus,
    CompletenessStatus,
    EvidenceRecord,
    EvidenceSufficiencyStatus,
    EvidenceSupportStatus,
    EvidenceVerificationReport,
    ExecutionContract,
    ExecutionResult,
    ExecutionStatus,
    ExecutionUnit,
    GroundedClaim,
    SourceConflict,
)


_YEAR_RE = re.compile(r"\b(20\d{2}(?:[-–]\d{2,4})?)\b")


def _norm(val: Optional[str]) -> str:
    return (val or "").strip().lower().replace("–", "-")


class ClaimEvidenceGraph:
    """Lightweight in-memory claim-evidence graph (no external graph DB)."""

    def __init__(self) -> None:
        self._evidence: Dict[str, EvidenceRecord] = {}
        self._claims: Dict[str, GroundedClaim] = {}
        self._req_to_evidence: Dict[str, List[str]] = {}
        self._req_to_claims: Dict[str, List[str]] = {}

    def add_evidence(self, record: EvidenceRecord) -> None:
        self._evidence[record.evidence_id] = record
        self._req_to_evidence.setdefault(record.requirement_id, []).append(record.evidence_id)

    def add_claim(self, claim: GroundedClaim) -> None:
        self._claims[claim.claim_id] = claim
        self._req_to_claims.setdefault(claim.requirement_id, []).append(claim.claim_id)

    def authorized_evidence_ids(self) -> Set[str]:
        return {eid for eid, ev in self._evidence.items() if ev.authorized_at_runtime}

    def get_evidence(self, evidence_id: str) -> Optional[EvidenceRecord]:
        return self._evidence.get(evidence_id)

    def claims_for_requirement(self, requirement_id: str) -> List[GroundedClaim]:
        return [self._claims[cid] for cid in self._req_to_claims.get(requirement_id, []) if cid in self._claims]

    def evidence_for_requirement(self, requirement_id: str) -> List[EvidenceRecord]:
        return [self._evidence[eid] for eid in self._req_to_evidence.get(requirement_id, []) if eid in self._evidence]


class EvidenceVerifier:
    """Stage 17.6: Verifies all 15 grounding & AURA academic applicability dimensions."""

    @profiled("evidence_verification")
    def verify(
        self,
        contract: ExecutionContract,
        results: Sequence[ExecutionResult],
    ) -> Tuple[EvidenceVerificationReport, ClaimEvidenceGraph]:
        t0 = time.perf_counter()
        report = EvidenceVerificationReport()
        graph = ClaimEvidenceGraph()

        unit_by_id: Dict[str, ExecutionUnit] = {
            u.requirement_id: u for u in contract.executable_units
        }
        auth_folders = contract.execution_input.authorization_scope.authorized_folders

        for res in results:
            rid = res.requirement_id
            unit = unit_by_id.get(rid)

            if res.status in (
                ExecutionStatus.OUT_OF_SCOPE,
                ExecutionStatus.BLOCKED,
                ExecutionStatus.BLOCKED_BY_DEPENDENCY,
                ExecutionStatus.CLARIFICATION_REQUIRED,
                ExecutionStatus.DEFERRED,
                ExecutionStatus.CANCELLED,
            ):
                report.sufficiency_by_requirement[rid] = EvidenceSufficiencyStatus.NOT_APPLICABLE
                report.completeness_by_requirement[rid] = CompletenessStatus.NOT_APPLICABLE
                continue

            if res.status in (ExecutionStatus.FAILED, ExecutionStatus.EXECUTION_UNCERTAIN):
                report.sufficiency_by_requirement[rid] = EvidenceSufficiencyStatus.UNAVAILABLE
                report.completeness_by_requirement[rid] = CompletenessStatus.INCOMPLETE
                report.recoverable_gaps[rid] = list(res.failure_refs or ["execution_failed"])
                continue

            applicable_evs: List[EvidenceRecord] = []
            partial_evs: List[EvidenceRecord] = []
            gap_reasons: List[str] = []

            for ev in res.evidence_records:
                # 1. Trusted runtime authorization (never trust untrusted boolean alone if folder unauthorized)
                folder_ok = (
                    (not auth_folders)
                    or (ev.provenance.folder is None)
                    or (ev.provenance.folder in auth_folders)
                )
                if not ev.authorized_at_runtime or not folder_ok:
                    ev.applicability_status = ApplicabilityStatus.NOT_APPLICABLE
                    ev.support_status = EvidenceSupportStatus.UNSUPPORTED
                    report.rejected_evidence_ids[ev.evidence_id] = "unauthorized_evidence"
                    continue

                # 2. AURA Academic & Entity Applicability Checks
                app_status, reasons = self._check_applicability(ev, unit)
                ev.applicability_status = app_status
                ev.applicability_reasons = reasons

                if app_status == ApplicabilityStatus.NOT_APPLICABLE:
                    ev.support_status = EvidenceSupportStatus.UNSUPPORTED
                    report.rejected_evidence_ids[ev.evidence_id] = ";".join(reasons)
                    gap_reasons.extend(reasons)
                    continue

                if app_status == ApplicabilityStatus.UNKNOWN:
                    # Do NOT treat unknown metadata as confirmed applicability when explicit year/batch was required
                    ev.support_status = EvidenceSupportStatus.UNVERIFIABLE
                    partial_evs.append(ev)
                    report.verified_evidence[ev.evidence_id] = ev
                    graph.add_evidence(ev)
                    gap_reasons.extend(reasons)
                    continue

                # Applicable or Partially Applicable
                ev.support_status = (
                    EvidenceSupportStatus.SUPPORTED
                    if app_status == ApplicabilityStatus.APPLICABLE
                    else EvidenceSupportStatus.PARTIALLY_SUPPORTED
                )
                applicable_evs.append(ev)
                report.verified_evidence[ev.evidence_id] = ev
                graph.add_evidence(ev)

            # 3. Conflict detection & authoritative supersession
            conflicts = self._detect_conflicts(rid, applicable_evs)
            report.conflicts.extend(conflicts)
            unresolved_conflicts = [c for c in conflicts if not c.resolved_by_authority]

            # 4. Sufficiency classification
            if unresolved_conflicts:
                report.sufficiency_by_requirement[rid] = EvidenceSufficiencyStatus.CONFLICTING
            elif applicable_evs:
                # Check if all required attributes are covered
                if unit and unit.required_attributes:
                    covered = {
                        a.lower()
                        for ev in applicable_evs
                        for a in ev.supported_attributes
                    }
                    missing_attrs = [
                        a for a in unit.required_attributes
                        if a.lower() not in covered
                        and not any(a.lower() in ev.content.lower() for ev in applicable_evs)
                    ]
                    if missing_attrs:
                        report.sufficiency_by_requirement[rid] = EvidenceSufficiencyStatus.PARTIALLY_SUFFICIENT
                        report.recoverable_gaps[rid] = [f"missing_attribute:{a}" for a in missing_attrs]
                    else:
                        report.sufficiency_by_requirement[rid] = EvidenceSufficiencyStatus.SUFFICIENT
                else:
                    report.sufficiency_by_requirement[rid] = EvidenceSufficiencyStatus.SUFFICIENT
            elif partial_evs:
                report.sufficiency_by_requirement[rid] = EvidenceSufficiencyStatus.PARTIALLY_SUFFICIENT
                if gap_reasons:
                    report.recoverable_gaps[rid] = sorted(set(gap_reasons))
            else:
                report.sufficiency_by_requirement[rid] = EvidenceSufficiencyStatus.INSUFFICIENT
                report.recoverable_gaps[rid] = sorted(set(gap_reasons or ["no_applicable_evidence"]))

            # 5. Completeness / Enumeration semantics
            if unit and unit.completeness_required:
                report.completeness_by_requirement[rid] = res.completeness
            else:
                report.completeness_by_requirement[rid] = CompletenessStatus.NOT_APPLICABLE

            # Update res.evidence_refs to verified evidence only
            res.evidence_refs = [
                ev.evidence_id for ev in res.evidence_records if ev.evidence_id in report.verified_evidence
            ]

        report.latency_ms = (time.perf_counter() - t0) * 1000.0
        return report, graph

    def _check_applicability(
        self,
        ev: EvidenceRecord,
        unit: Optional[ExecutionUnit],
    ) -> Tuple[ApplicabilityStatus, List[str]]:
        if unit is None:
            return ApplicabilityStatus.APPLICABLE, []

        reasons: List[str] = []

        # Entity identity check (e.g. course code or faculty name)
        if unit.entity_refs and ev.entity_refs:
            req_ents = {_norm(e) for e in unit.entity_refs}
            ev_ents = {_norm(e) for e in ev.entity_refs}
            if not (req_ents & ev_ents):
                reasons.append("wrong_entity")
                return ApplicabilityStatus.NOT_APPLICABLE, reasons

        # Academic year check (verified metadata, never relying on filename alone)
        if unit.academic_year:
            if ev.academic_year:
                if _norm(ev.academic_year) != _norm(unit.academic_year):
                    reasons.append(f"wrong_academic_year:{ev.academic_year}!={unit.academic_year}")
                    return ApplicabilityStatus.NOT_APPLICABLE, reasons
            else:
                # Unknown metadata must NOT be treated as confirmed applicability
                reasons.append("unknown_academic_year_metadata")

        # Semester / term check (course vs. course offering)
        if unit.semester and ev.semester:
            if _norm(ev.semester) != _norm(unit.semester):
                reasons.append(f"wrong_semester:{ev.semester}!={unit.semester}")
                return ApplicabilityStatus.NOT_APPLICABLE, reasons

        # Admission batch check (distinct from current academic year)
        if unit.admission_batch:
            if ev.admission_batch:
                if _norm(ev.admission_batch) != _norm(unit.admission_batch):
                    reasons.append(f"wrong_admission_batch:{ev.admission_batch}!={unit.admission_batch}")
                    return ApplicabilityStatus.NOT_APPLICABLE, reasons
            else:
                reasons.append("unknown_admission_batch_metadata")

        # Programme check
        if unit.programme and ev.applicable_programmes:
            prog_set = {_norm(p) for p in ev.applicable_programmes}
            if _norm(unit.programme) not in prog_set and "all" not in prog_set:
                reasons.append(f"wrong_programme:{unit.programme}")
                return ApplicabilityStatus.NOT_APPLICABLE, reasons

        if reasons:
            return ApplicabilityStatus.UNKNOWN, reasons
        return ApplicabilityStatus.APPLICABLE, []

    def _detect_conflicts(
        self,
        requirement_id: str,
        evidence: Sequence[EvidenceRecord],
    ) -> List[SourceConflict]:
        """Detect explicit factual conflicts (e.g., differing percentages/values for the same attribute)."""
        conflicts: List[SourceConflict] = []
        if len(evidence) < 2:
            return conflicts

        pct_re = re.compile(r"\b(\d{1,3})\s*%")
        for i in range(len(evidence)):
            for j in range(i + 1, len(evidence)):
                a, b = evidence[i], evidence[j]
                # Explicit document-level supersession always applies even without shared_attrs
                if a.provenance.supersedes_id and a.provenance.supersedes_id == b.provenance.document_id:
                    b.applicability_status = ApplicabilityStatus.NOT_APPLICABLE
                    continue
                if b.provenance.supersedes_id and b.provenance.supersedes_id == a.provenance.document_id:
                    a.applicability_status = ApplicabilityStatus.NOT_APPLICABLE
                    continue
                shared_attrs = set(x.lower() for x in a.supported_attributes) & set(
                    x.lower() for x in b.supported_attributes
                )
                nums_a = set(pct_re.findall(a.content))
                nums_b = set(pct_re.findall(b.content))
                if not shared_attrs and not (nums_a and nums_b and nums_a != nums_b):
                    continue
                attr_label = sorted(shared_attrs)[0] if shared_attrs else "numeric_policy_value"
                if nums_a and nums_b and nums_a != nums_b:
                    # Check explicit supersession (non-null) or strict authority rank dominance
                    if (a.provenance.supersedes_id and a.provenance.supersedes_id == b.provenance.document_id) or (
                        a.provenance.authority_rank > b.provenance.authority_rank
                    ):
                        conflicts.append(
                            SourceConflict(
                                requirement_id=requirement_id,
                                evidence_id_a=a.evidence_id,
                                evidence_id_b=b.evidence_id,
                                attribute=attr_label,
                                description=f"Resolved by authoritative source {a.evidence_id} over {b.evidence_id}.",
                                resolved_by_authority=True,
                                winning_evidence_id=a.evidence_id,
                            )
                        )
                    elif (b.provenance.supersedes_id and b.provenance.supersedes_id == a.provenance.document_id) or (
                        b.provenance.authority_rank > a.provenance.authority_rank
                    ):
                        conflicts.append(
                            SourceConflict(
                                requirement_id=requirement_id,
                                evidence_id_a=a.evidence_id,
                                evidence_id_b=b.evidence_id,
                                attribute=attr_label,
                                description=f"Resolved by authoritative source {b.evidence_id} over {a.evidence_id}.",
                                resolved_by_authority=True,
                                winning_evidence_id=b.evidence_id,
                            )
                        )
                    else:
                        a.applicability_status = ApplicabilityStatus.CONFLICTING
                        b.applicability_status = ApplicabilityStatus.CONFLICTING
                        conflicts.append(
                            SourceConflict(
                                requirement_id=requirement_id,
                                evidence_id_a=a.evidence_id,
                                evidence_id_b=b.evidence_id,
                                attribute=attr_label,
                                description=(
                                    f"Conflicting figures between {a.provenance.title} ({sorted(nums_a)}%) "
                                    f"and {b.provenance.title} ({sorted(nums_b)}%)."
                                ),
                                resolved_by_authority=False,
                            )
                        )
        return conflicts
