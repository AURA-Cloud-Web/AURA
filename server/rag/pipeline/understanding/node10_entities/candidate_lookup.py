"""Authorized entity candidate lookup backed by AURA's entity index & metadata."""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from ..semantic_schemas import AuthorizationScope, EntityCandidate
from .ontology import AMBIGUOUS_COURSE_ABBREVIATIONS, PROGRAMME_ALIASES

logger = logging.getLogger(__name__)

_DEFAULT_VECTOR_STORE_DIR = Path(__file__).resolve().parent.parent.parent / "vector_store"


@dataclass(frozen=True)
class EntityRecord:
    """Single indexed entity record with server-side authorization metadata."""
    canonical_id: str
    entity_type: str
    canonical_name: str
    aliases: tuple[str, ...] = ()
    authorization_scope: tuple[str, ...] = ("public",)
    temporal_scope: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").strip().casefold()).strip()


def _is_authorized(record_auth: tuple[str, ...], scope: AuthorizationScope) -> bool:
    """Server-side RBAC check: candidate is visible iff at least one role overlaps."""
    if not record_auth:
        return False
    allowed = set(scope.allowed_roles or ("public",))
    return any(role in allowed for role in record_auth)


class AuthorizedEntityIndex:
    """Authorized candidate lookup with 4-tier priority:
    1. Exact canonical identifier
    2. Exact normalized name
    3. Known alias
    4. Token-based / fuzzy matching (candidates only; never auto-identifies)

    Authorization is enforced BEFORE any candidate becomes visible to the engine,
    diagnostics, or user-facing output.
    """

    def __init__(self, records: list[EntityRecord] | tuple[EntityRecord, ...] = (), *, load_error: str | None = None):
        self._records: tuple[EntityRecord, ...] = tuple(records)
        self.load_error = load_error
        self._by_id: dict[str, list[EntityRecord]] = {}
        self._by_name: dict[str, list[EntityRecord]] = {}
        self._by_alias: dict[str, list[EntityRecord]] = {}

        for rec in self._records:
            cid_key = rec.canonical_id.casefold()
            self._by_id.setdefault(cid_key, []).append(rec)
            name_key = _norm_key(rec.canonical_name)
            if name_key:
                self._by_name.setdefault(name_key, []).append(rec)
            for al in rec.aliases:
                al_key = _norm_key(al)
                if al_key:
                    self._by_alias.setdefault(al_key, []).append(rec)

    @property
    def is_available(self) -> bool:
        return self.load_error is None and len(self._records) > 0

    @classmethod
    def from_records(cls, records: list[EntityRecord] | tuple[EntityRecord, ...]) -> AuthorizedEntityIndex:
        return cls(records)

    @classmethod
    def from_vector_store(cls, vector_store_dir: Path | str | None = None) -> AuthorizedEntityIndex:
        """Load authorized entity index from AURA's actual entity_index.json & metadata.json."""
        vdir = Path(vector_store_dir) if vector_store_dir else _DEFAULT_VECTOR_STORE_DIR
        entity_path = vdir / "entity_index.json"
        meta_path = vdir / "metadata.json"

        if not entity_path.exists():
            return cls((), load_error="entity_index_missing")

        try:
            entity_data = json.loads(entity_path.read_text(encoding="utf-8"))
            if not isinstance(entity_data, dict):
                return cls((), load_error="entity_index_corrupted")
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            logger.warning("Failed to load entity_index.json: %s", exc)
            return cls((), load_error=f"entity_index_corrupted:{type(exc).__name__}")

        # Build chunk_id -> authorization & offering metadata lookup when metadata.json exists
        chunk_meta: dict[str, dict[str, Any]] = {}
        if meta_path.exists():
            try:
                raw_chunks = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(raw_chunks, list):
                    for ch in raw_chunks:
                        cid = ch.get("chunk_id")
                        if cid:
                            chunk_meta[cid] = ch
            except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
                logger.warning("Failed to load metadata.json for authorization scoping: %s", exc)
                # Fail-closed: if metadata is corrupted we cannot verify chunk auth roles
                return cls((), load_error=f"metadata_corrupted:{type(exc).__name__}")

        records: list[EntityRecord] = []

        def _roles_for_chunks(chunk_ids: list[str]) -> tuple[str, ...]:
            roles: set[str] = set()
            for cid in chunk_ids:
                ch = chunk_meta.get(cid)
                if ch:
                    auth = ch.get("authorization", ["public"])
                    if isinstance(auth, str):
                        roles.add(auth)
                    elif isinstance(auth, list):
                        roles.update(str(r) for r in auth)
            return tuple(sorted(roles)) if roles else ("public",)

        # 1. Faculty
        for name, chunk_ids in (entity_data.get("faculty_name") or {}).items():
            if not isinstance(name, str) or not name.strip():
                continue
            auth = _roles_for_chunks(chunk_ids)
            last_name = name.strip().split()[-1]
            aliases = (f"Prof {name}", f"Professor {name}", f"Dr {name}", f"Prof. {last_name}", f"Professor {last_name}")
            records.append(
                EntityRecord(
                    canonical_id=f"faculty:{_norm_key(name).replace(' ', '_')}",
                    entity_type="FACULTY",
                    canonical_name=name.strip(),
                    aliases=aliases,
                    authorization_scope=auth,
                    metadata={"chunk_count": len(chunk_ids)},
                )
            )

        # 2. Alumni
        for name, chunk_ids in (entity_data.get("alumni_name") or {}).items():
            if not isinstance(name, str) or not name.strip():
                continue
            records.append(
                EntityRecord(
                    canonical_id=f"alumni:{_norm_key(name).replace(' ', '_')}",
                    entity_type="ALUMNI",
                    canonical_name=name.strip(),
                    authorization_scope=_roles_for_chunks(chunk_ids),
                    metadata={"chunk_count": len(chunk_ids)},
                )
            )

        # 3. Courses + Course Offerings (preserving distinct offerings!)
        for code, chunk_ids in (entity_data.get("course_code") or {}).items():
            if not isinstance(code, str) or not code.strip():
                continue
            clean_code = code.strip().upper()
            auth = _roles_for_chunks(chunk_ids)
            course_names: set[str] = set()
            offerings: set[tuple[str, str, str]] = set()
            for cid in chunk_ids:
                ch = chunk_meta.get(cid)
                if not ch:
                    continue
                cname = ch.get("course_name")
                if isinstance(cname, str) and cname.strip():
                    course_names.add(cname.strip())
                ay = str(ch.get("academic_year") or "")
                sem = str(ch.get("semester") or "")
                fac = ch.get("faculty_name")
                facs = fac if isinstance(fac, list) else ([fac] if fac else [""])
                for f in facs:
                    if ay or sem or f:
                        offerings.add((str(f or ""), ay, sem))

            records.append(
                EntityRecord(
                    canonical_id=clean_code,
                    entity_type="COURSE",
                    canonical_name=clean_code,
                    aliases=tuple(sorted(course_names)),
                    authorization_scope=auth,
                    metadata={
                        "course_names": sorted(course_names),
                        "offering_count": len(offerings),
                        "has_multiple_offerings": len(offerings) > 1,
                    },
                )
            )
            for fac_name, ay, sem in sorted(offerings):
                if not (fac_name or ay or sem):
                    continue
                off_id = f"{clean_code}:{ay or 'any'}:{sem or 'any'}:{_norm_key(fac_name).replace(' ', '_') or 'any'}"
                records.append(
                    EntityRecord(
                        canonical_id=off_id,
                        entity_type="COURSE_OFFERING",
                        canonical_name=f"{clean_code} ({' / '.join(x for x in (fac_name, sem, ay) if x)})",
                        aliases=(clean_code,),
                        authorization_scope=auth,
                        temporal_scope=ay or sem or None,
                        metadata={
                            "course_code": clean_code,
                            "instructor": fac_name or None,
                            "academic_year": ay or None,
                            "semester": sem or None,
                        },
                    )
                )

        # 4. Programmes (from entity_index + canonical aliases)
        seen_prog_ids: set[str] = set()
        for pname, chunk_ids in (entity_data.get("program_name") or {}).items():
            if not isinstance(pname, str) or not pname.strip():
                continue
            pid = f"prog:{_norm_key(pname).replace(' ', '_')}"
            seen_prog_ids.add(pid)
            records.append(
                EntityRecord(
                    canonical_id=pid,
                    entity_type="PROGRAMME",
                    canonical_name=pname.strip(),
                    authorization_scope=_roles_for_chunks(chunk_ids),
                )
            )
        for prog_id, canonical in PROGRAMME_ALIASES.values():
            if prog_id not in seen_prog_ids:
                seen_prog_ids.add(prog_id)
                all_aliases = tuple(k for k, (pid2, _) in PROGRAMME_ALIASES.items() if pid2 == prog_id)
                records.append(
                    EntityRecord(
                        canonical_id=prog_id,
                        entity_type="PROGRAMME",
                        canonical_name=canonical,
                        aliases=all_aliases,
                        authorization_scope=("public",),
                    )
                )

        # 5. Events
        for ename, chunk_ids in (entity_data.get("event_name") or {}).items():
            if not isinstance(ename, str) or not ename.strip():
                continue
            records.append(
                EntityRecord(
                    canonical_id=f"event:{_norm_key(ename).replace(' ', '_')[:48]}",
                    entity_type="EVENT",
                    canonical_name=ename.strip(),
                    authorization_scope=_roles_for_chunks(chunk_ids),
                )
            )

        return cls(records)

    def lookup(
        self,
        mention: str,
        *,
        authorization_scope: AuthorizationScope,
        entity_types: tuple[str, ...] | None = None,
        max_candidates: int = 8,
    ) -> tuple[tuple[EntityCandidate, ...], float]:
        """Search authorized candidates in strict priority order:
        1. exact_id -> 2. exact_name -> 3. alias -> 4. token_fuzzy.

        Unauthorized records are filtered out BEFORE scoring or returning.
        """
        t0 = time.perf_counter()
        raw = (mention or "").strip()
        if not raw or not self._records:
            return (), (time.perf_counter() - t0) * 1000.0

        allowed_types = set(entity_types) if entity_types else None
        results: list[EntityCandidate] = []
        seen_ids: set[str] = set()

        def _emit(rec: EntityRecord, method: str, score: float, evidence: str) -> None:
            if rec.canonical_id in seen_ids:
                return
            if allowed_types and rec.entity_type not in allowed_types:
                return
            # CRITICAL: server-side authorization boundary!
            if not _is_authorized(rec.authorization_scope, authorization_scope):
                return
            seen_ids.add(rec.canonical_id)
            results.append(
                EntityCandidate(
                    candidate_id=rec.canonical_id,
                    entity_type=rec.entity_type,
                    canonical_name=rec.canonical_name,
                    matching_method=method,
                    matching_evidence=evidence,
                    score=round(score, 4),
                    metadata=dict(rec.metadata),
                    authorization_scope=rec.authorization_scope,
                    temporal_scope=rec.temporal_scope,
                )
            )

        # Tier 1: Exact canonical ID
        for rec in self._by_id.get(raw.casefold(), ()):
            _emit(rec, "exact_id", 1.0, raw)

        # Tier 2: Exact normalized name
        norm = _norm_key(raw)
        for rec in self._by_name.get(norm, ()):
            _emit(rec, "exact_name", 0.98, norm)

        # Tier 3: Known alias (including abbreviation expansion like ML -> Machine Learning)
        for rec in self._by_alias.get(norm, ()):
            _emit(rec, "alias", 0.92, norm)

        expanded_terms = AMBIGUOUS_COURSE_ABBREVIATIONS.get(raw.upper(), ())
        for exp in expanded_terms:
            exp_norm = _norm_key(exp)
            for rec in self._by_name.get(exp_norm, ()):
                _emit(rec, "alias", 0.88, f"{raw}->{exp}")
            for rec in self._by_alias.get(exp_norm, ()):
                _emit(rec, "alias", 0.86, f"{raw}->{exp}")
            # Substring match on course aliases/names for abbreviations like ML
            for rec in self._records:
                if rec.canonical_id in seen_ids:
                    continue
                if allowed_types and rec.entity_type not in allowed_types:
                    continue
                if not _is_authorized(rec.authorization_scope, authorization_scope):
                    continue
                haystack = " ".join((rec.canonical_name, *rec.aliases)).casefold()
                if exp.casefold() in haystack:
                    _emit(rec, "alias", 0.82, f"{raw}->{exp}")
                    if len(results) >= max_candidates:
                        break

        # Tier 4: Token-based / fuzzy matching (only when exact/alias found nothing)
        if not results and len(norm) >= 3:
            query_tokens = set(norm.split())
            scored: list[tuple[float, EntityRecord, str]] = []
            for rec in self._records:
                if allowed_types and rec.entity_type not in allowed_types:
                    continue
                if not _is_authorized(rec.authorization_scope, authorization_scope):
                    continue
                cand_norm = _norm_key(rec.canonical_name)
                if not cand_norm:
                    continue
                ratio = SequenceMatcher(None, norm, cand_norm).ratio()
                cand_tokens = set(cand_norm.split())
                overlap = len(query_tokens & cand_tokens) / max(1, len(query_tokens | cand_tokens))
                best = max(ratio, overlap)
                if best >= 0.72:
                    scored.append((best, rec, f"fuzzy={best:.2f}"))
            scored.sort(key=lambda x: x[0], reverse=True)
            for sc, rec, ev in scored[:max_candidates]:
                _emit(rec, "token_fuzzy", sc, ev)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return tuple(results[:max_candidates]), elapsed_ms
