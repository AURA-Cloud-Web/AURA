"""Stage 12.2: Authorized Hierarchical Folder Registry for AURA Node 12.

Derives a versioned hierarchical folder tree (Category -> Subcategory -> Nested Folder)
programmatically from `server/rag/pipeline/vector_store/metadata.json` (or injected chunks).
Enforces:
- Canonical path-segment matching (spaces & Unicode preserved; traversal & prefix-bypass blocked)
- Authorization-safe per-role views (never leaks restricted folder names, titles, keywords, or counts)
- Filename-vs-metadata mismatch detection (e.g. Autumn2025 filename vs 2026-27 academic_year)
- Atomic reload and degraded fail-safe fallback when metadata is unavailable.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from pipeline.retrieval.rbac import get_allowed_roles

from .schemas import (
    AuthorizedFolderView,
    FolderMetadataMismatch,
    FolderProfile,
    RegistryHealthStatus,
    RegistrySnapshotMetadata,
)

logger = logging.getLogger(__name__)

_DEFAULT_METADATA_PATH = (
    Path(__file__).resolve().parent.parent / "vector_store" / "metadata.json"
)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9\u0900-\u097F\u0A80-\u0AFF]{2,}")
_PATH_YEAR_RE = re.compile(r"(?:autumn|winter|spring|summer)?[-_\s]*(20\d{2})(?:[-_](\d{2}))?", re.IGNORECASE)
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
    "has", "have", "had", "not", "but", "can", "will", "all", "any", "into",
    "about", "more", "than", "also", "such", "their", "there", "these", "those",
    "dau", "daiict", "university", "document", "page", "section", "markdown", "data",
})

_SEGMENT_ALIASES = {
    "student&faculty": "student_faculty",
    "student & faculty": "student_faculty",
    "student-faculty": "student_faculty",
}


# ── Path-Safety & Canonical Segment Helpers ───────────────────────────────


def is_safe_folder_path(raw_path: str) -> bool:
    """Reject traversal, null bytes, control chars, drive prefixes, and malformed paths."""
    if not raw_path or not isinstance(raw_path, str):
        return False
    if "\x00" in raw_path or "\n" in raw_path or "\r" in raw_path:
        return False
    normalized = raw_path.replace("\\", "/").strip()
    if not normalized:
        return False
    # Reject absolute paths or Windows drive letters
    if normalized.startswith("/") or re.match(r"^[a-zA-Z]:", normalized):
        return False
    segments = [s for s in normalized.split("/") if s != ""]
    if not segments:
        return False
    for seg in segments:
        if seg in (".", "..") or ".." in seg:
            return False
    return True


def canonicalize_folder_path(raw_path: str, *, strip_filename: bool = False) -> str | None:
    """Normalize a folder or file relative_path to a canonical POSIX folder_id without leading 'data/'.

    Preserves spaces and Unicode characters in valid folder names (e.g., 'academics/course policies/autumn').
    Returns None if the path is unsafe or empty.
    """
    if not raw_path or not isinstance(raw_path, str):
        return None
    if "\x00" in raw_path or "\n" in raw_path or "\r" in raw_path:
        return None
    cleaned = raw_path.replace("\\", "/").strip()
    if cleaned.startswith("/") or re.match(r"^[a-zA-Z]:", cleaned):
        return None
    raw_segments = [s.strip() for s in cleaned.split("/") if s.strip() != ""]
    if not raw_segments:
        return None
    for seg in raw_segments:
        if seg in (".", "..") or ".." in seg:
            return None
    if raw_segments and raw_segments[0].lower() == "data":
        raw_segments = raw_segments[1:]
    if strip_filename and raw_segments:
        last = raw_segments[-1]
        if "." in last and not last.startswith("."):
            raw_segments = raw_segments[:-1]
    if not raw_segments:
        return None
    canonical_segments: list[str] = []
    for seg in raw_segments:
        low = seg.lower()
        canonical_segments.append(_SEGMENT_ALIASES.get(low, low))
    return "/".join(canonical_segments)


def folder_segments(folder_id: str) -> tuple[str, ...]:
    canon = canonicalize_folder_path(folder_id)
    if not canon:
        return ()
    return tuple(canon.split("/"))


def folder_matches_or_descendant(candidate_folder: str, target_folder: str) -> bool:
    """True iff candidate_folder equals target_folder or is a strict path-segment descendant.

    Prevents prefix bypass: 'academics/course policies_old' does NOT match 'academics/course policies'.
    """
    c_segs = folder_segments(candidate_folder)
    t_segs = folder_segments(target_folder)
    if not c_segs or not t_segs or len(c_segs) < len(t_segs):
        return False
    return c_segs[: len(t_segs)] == t_segs


def ancestor_folder_ids(folder_id: str) -> tuple[str, ...]:
    """Return all ancestor folder_ids from top-level down to immediate parent (excluding self)."""
    segs = folder_segments(folder_id)
    if len(segs) <= 1:
        return ()
    return tuple("/".join(segs[:i]) for i in range(1, len(segs)))


def _normalize_auth_roles(raw_auth: Any) -> tuple[str, ...]:
    if not raw_auth:
        return ()
    if isinstance(raw_auth, str):
        raw_list = [raw_auth]
    elif isinstance(raw_auth, (list, tuple, set, frozenset)):
        raw_list = list(raw_auth)
    else:
        return ()
    roles = sorted({
        ("public" if str(r).strip().lower() == "guest" else str(r).strip().lower())
        for r in raw_list
        if str(r).strip()
    })
    return tuple(roles)


def _extract_keywords(texts: Iterable[str], limit: int = 40) -> tuple[str, ...]:
    counts: Counter[str] = Counter()
    for text in texts:
        if not text:
            continue
        for tok in _TOKEN_RE.findall(str(text).lower()):
            if tok not in _STOPWORDS and not tok.isdigit() and len(tok) <= 32:
                counts[tok] += 1
    return tuple(tok for tok, _ in counts.most_common(limit))


def _detect_path_metadata_mismatch(
    folder_id: str,
    rel_path: str,
    chunk: dict[str, Any],
) -> FolderMetadataMismatch | None:
    meta_ay = str(chunk.get("academic_year") or "").strip()
    if not meta_ay or not rel_path:
        return None
    m = _PATH_YEAR_RE.search(os.path.basename(rel_path))
    if not m:
        return None
    path_year = m.group(1)
    # e.g. Autumn2025 vs academic_year="2026-27"
    if path_year not in meta_ay:
        # Check if academic_year is e.g. 2025-26 when path says 2025 (compatible)
        ay_years = re.findall(r"20\d{2}", meta_ay)
        if ay_years and path_year not in ay_years:
            # Also check 2-digit second year (e.g. 2024-25 includes 2025)
            m_span = re.match(r"^(20\d{2})\s*[-/]\s*(\d{2})$", meta_ay)
            if m_span:
                second_full = m_span.group(1)[:2] + m_span.group(2)
                if path_year == second_full:
                    return None
            return FolderMetadataMismatch(
                folder_id=folder_id,
                relative_path=rel_path,
                field_name="academic_year",
                path_value=path_year,
                metadata_value=meta_ay,
            )
    return None


# ── Internal Chunk Record for Fast Scoped View Materialization ────────────


class _IndexedChunkSummary:
    """Lightweight per-chunk summary retained in memory for zero-leak role-scoped views."""

    __slots__ = (
        "folder_id",
        "doc_id",
        "rel_path",
        "auth_roles",
        "category",
        "document_type",
        "academic_year",
        "semester",
        "program_name",
        "course_code",
        "faculty_name",
        "title",
        "headings",
    )

    def __init__(self, folder_id: str, chunk: dict[str, Any]) -> None:
        self.folder_id = folder_id
        self.doc_id = str(chunk.get("document_id") or chunk.get("relative_path") or chunk.get("source_file") or "")
        self.rel_path = str(chunk.get("relative_path") or chunk.get("source_file") or "")
        self.auth_roles = frozenset(_normalize_auth_roles(chunk.get("authorization")))
        self.category = str(chunk.get("category") or "").strip().lower()
        self.document_type = str(chunk.get("document_type") or "").strip().lower()
        self.academic_year = str(chunk.get("academic_year") or "").strip()
        self.semester = str(chunk.get("semester") or "").strip().lower()
        self.program_name = str(chunk.get("program_name") or "").strip()
        self.course_code = str(chunk.get("course_code") or "").strip().upper()
        self.faculty_name = str(chunk.get("faculty_name") or "").strip()
        self.title = str(chunk.get("title") or "").strip()
        self.headings = " ".join(
            str(chunk.get(k) or "").strip() for k in ("h1", "h2", "h3") if chunk.get(k)
        )


# ── Authorized Hierarchical Folder Registry ───────────────────────────────


class AuthorizedFolderRegistry:
    """Versioned, thread-safe, authorization-enforcing hierarchical folder registry."""

    def __init__(
        self,
        *,
        chunks: list[_IndexedChunkSummary],
        mismatches_by_folder: dict[str, tuple[FolderMetadataMismatch, ...]],
        metadata: RegistrySnapshotMetadata,
        source_path: Path | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._chunks = chunks
        self._mismatches_by_folder = mismatches_by_folder
        self._metadata = metadata
        self._source_path = source_path
        self._view_cache: dict[tuple[str, tuple[str, ...]], AuthorizedFolderView] = {}
        self._entity_folder_cache: dict[tuple[str, ...], dict[str, tuple[str, ...]]] = {}

    @property
    def snapshot_metadata(self) -> RegistrySnapshotMetadata:
        with self._lock:
            return self._metadata

    @property
    def health(self) -> RegistryHealthStatus:
        with self._lock:
            return self._metadata.health

    @property
    def version(self) -> str:
        with self._lock:
            return self._metadata.registry_version

    @classmethod
    def from_chunks(
        cls,
        raw_chunks: Iterable[dict[str, Any]],
        *,
        source_label: str = "in_memory",
        source_path: Path | None = None,
    ) -> "AuthorizedFolderRegistry":
        summaries: list[_IndexedChunkSummary] = []
        mismatches_acc: dict[str, dict[tuple[str, str, str], FolderMetadataMismatch]] = defaultdict(dict)
        folder_set: set[str] = set()
        doc_set: set[str] = set()
        hasher = hashlib.sha256()

        for chunk in raw_chunks:
            if not isinstance(chunk, dict):
                continue
            rel_path = str(chunk.get("relative_path") or chunk.get("path") or chunk.get("source_file") or "")
            folder_id = canonicalize_folder_path(rel_path, strip_filename=True)
            if not folder_id:
                cluster = str(chunk.get("cluster") or "").strip()
                folder_id = canonicalize_folder_path(cluster, strip_filename=False)
            if not folder_id:
                continue

            summary = _IndexedChunkSummary(folder_id, chunk)
            summaries.append(summary)
            folder_set.add(folder_id)
            for anc in ancestor_folder_ids(folder_id):
                folder_set.add(anc)
            if summary.doc_id:
                doc_set.add(summary.doc_id)

            mismatch = _detect_path_metadata_mismatch(folder_id, rel_path, chunk)
            if mismatch is not None:
                mkey = (mismatch.relative_path, mismatch.field_name, mismatch.metadata_value)
                mismatches_acc[folder_id][mkey] = mismatch

        for fid in sorted(folder_set):
            hasher.update(fid.encode("utf-8"))
            hasher.update(b"\n")
        hasher.update(f"{len(summaries)}:{len(doc_set)}".encode("utf-8"))
        version = f"v1-{hasher.hexdigest()[:12]}"

        mismatches_frozen = {
            fid: tuple(sorted(m_map.values(), key=lambda m: (m.relative_path, m.field_name)))
            for fid, m_map in mismatches_acc.items()
        }
        total_mismatches = sum(len(v) for v in mismatches_frozen.values())

        meta = RegistrySnapshotMetadata(
            registry_version=version,
            source_path=source_label,
            loaded_at_epoch=time.time(),
            total_folders=len(folder_set),
            total_documents=len(doc_set),
            total_chunks=len(summaries),
            health=RegistryHealthStatus.HEALTHY if summaries else RegistryHealthStatus.DEGRADED,
            mismatch_count=total_mismatches,
            notes=() if summaries else ("empty_corpus_chunks",),
        )
        return cls(
            chunks=summaries,
            mismatches_by_folder=mismatches_frozen,
            metadata=meta,
            source_path=source_path,
        )

    @classmethod
    def from_vector_store(
        cls,
        metadata_path: str | Path | None = None,
    ) -> "AuthorizedFolderRegistry":
        path = Path(metadata_path) if metadata_path is not None else _DEFAULT_METADATA_PATH
        if not path.exists():
            logger.warning("Node 12 registry metadata.json not found at %s; returning unavailable registry", path)
            return cls.unavailable(reason=f"metadata_not_found:{path.name}", source_path=path)
        try:
            with path.open("r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, list):
                return cls.unavailable(reason="metadata_invalid_format", source_path=path)
            return cls.from_chunks(raw, source_label=str(path), source_path=path)
        except Exception as exc:
            logger.warning("Node 12 registry failed to load %s: %s", path, exc)
            return cls.unavailable(reason=f"metadata_load_error:{type(exc).__name__}", source_path=path)

    @classmethod
    def unavailable(
        cls,
        *,
        reason: str = "registry_unavailable",
        source_path: Path | None = None,
    ) -> "AuthorizedFolderRegistry":
        meta = RegistrySnapshotMetadata(
            registry_version="unavailable",
            source_path=str(source_path) if source_path else "unavailable",
            loaded_at_epoch=time.time(),
            total_folders=0,
            total_documents=0,
            total_chunks=0,
            health=RegistryHealthStatus.UNAVAILABLE,
            mismatch_count=0,
            notes=(reason,),
        )
        return cls(chunks=[], mismatches_by_folder={}, metadata=meta, source_path=source_path)

    def reload(self) -> RegistrySnapshotMetadata:
        """Atomically reload registry from its backing metadata_path; keep previous snapshot on error."""
        if self._source_path is None:
            return self.snapshot_metadata
        fresh = self.from_vector_store(self._source_path)
        if fresh.health == RegistryHealthStatus.UNAVAILABLE:
            return self.snapshot_metadata
        with self._lock:
            self._chunks = fresh._chunks
            self._mismatches_by_folder = fresh._mismatches_by_folder
            self._metadata = fresh._metadata
            self._view_cache.clear()
            self._entity_folder_cache.clear()
            return self._metadata

    def get_authorized_view(
        self,
        effective_role: str = "public",
        allowed_roles: Iterable[str] | None = None,
    ) -> AuthorizedFolderView:
        """Return a leak-free, role-filtered hierarchical folder view.

        Fail-closed: empty/invalid roles yield an empty view.
        Zero-leak: restricted folder names, titles, keywords, entities, and chunk counts
        are computed EXCLUSIVELY from chunks authorized for `allowed_roles`.
        """
        eff = (effective_role or "").strip().lower()
        if allowed_roles is None:
            resolved_roles = tuple(sorted(set(get_allowed_roles(eff or "public")))) if eff else ()
        else:
            resolved_roles = tuple(sorted({
                ("public" if str(r).strip().lower() == "guest" else str(r).strip().lower())
                for r in allowed_roles
                if str(r).strip()
            }))

        if not eff or not resolved_roles:
            return AuthorizedFolderView(
                registry_version=self.version,
                effective_role=eff or "unknown",
                allowed_roles=(),
                health=self.health,
                folders={},
                top_level_folders=(),
                notes=("fail_closed_missing_authorization",),
            )

        cache_key = (eff, resolved_roles)
        with self._lock:
            cached = self._view_cache.get(cache_key)
            if cached is not None:
                return cached

            if self._metadata.health == RegistryHealthStatus.UNAVAILABLE or not self._chunks:
                view = AuthorizedFolderView(
                    registry_version=self._metadata.registry_version,
                    effective_role=eff,
                    allowed_roles=resolved_roles,
                    health=self._metadata.health,
                    folders={},
                    top_level_folders=(),
                    notes=self._metadata.notes or ("registry_empty",),
                )
                self._view_cache[cache_key] = view
                return view

            role_set = frozenset(resolved_roles)
            # Accumulate strictly authorized chunks per folder (and roll up into ancestors)
            direct_chunks: dict[str, list[_IndexedChunkSummary]] = defaultdict(list)
            folder_has_unauthorized: set[str] = set()
            all_authorized_folders: set[str] = set()

            for ch in self._chunks:
                if ch.auth_roles and ch.auth_roles.intersection(role_set):
                    direct_chunks[ch.folder_id].append(ch)
                    all_authorized_folders.add(ch.folder_id)
                    for anc in ancestor_folder_ids(ch.folder_id):
                        all_authorized_folders.add(anc)
                else:
                    folder_has_unauthorized.add(ch.folder_id)

            # Build parent -> children map strictly within authorized folders
            children_map: dict[str, set[str]] = defaultdict(set)
            for fid in all_authorized_folders:
                segs = fid.split("/")
                if len(segs) > 1:
                    parent = "/".join(segs[:-1])
                    if parent in all_authorized_folders:
                        children_map[parent].add(fid)

            # Aggregate chunks per folder (including descendants for parent profiles)
            subtree_chunks: dict[str, list[_IndexedChunkSummary]] = defaultdict(list)
            for fid, ch_list in direct_chunks.items():
                subtree_chunks[fid].extend(ch_list)
                for anc in ancestor_folder_ids(fid):
                    subtree_chunks[anc].extend(ch_list)

            # Build co-occurrence relationships between folders sharing courses/faculty/programs
            entity_to_folders: dict[str, set[str]] = defaultdict(set)
            for fid, ch_list in direct_chunks.items():
                for ch in ch_list:
                    if ch.course_code:
                        entity_to_folders[f"course:{ch.course_code}"].add(fid)
                    if ch.faculty_name:
                        entity_to_folders[f"faculty:{ch.faculty_name.lower()}"].add(fid)
                    if ch.program_name:
                        entity_to_folders[f"program:{ch.program_name.lower()}"].add(fid)

            related_counts: dict[str, Counter[str]] = defaultdict(Counter)
            for fids in entity_to_folders.values():
                if 2 <= len(fids) <= 8:
                    sorted_fids = sorted(fids)
                    for i, f1 in enumerate(sorted_fids):
                        for f2 in sorted_fids[i + 1 :]:
                            related_counts[f1][f2] += 1
                            related_counts[f2][f1] += 1

            # Build FolderProfile objects
            profiles: dict[str, FolderProfile] = {}
            for fid in sorted(all_authorized_folders):
                ch_list = subtree_chunks.get(fid, [])
                segs = fid.split("/")
                parent_id = "/".join(segs[:-1]) if len(segs) > 1 else None
                docs = {c.doc_id for c in ch_list if c.doc_id}
                cats = sorted({c.category for c in ch_list if c.category})
                dtypes = sorted({c.document_type for c in ch_list if c.document_type})
                ays = sorted({c.academic_year for c in ch_list if c.academic_year})
                sems = sorted({c.semester for c in ch_list if c.semester})
                progs = sorted({c.program_name for c in ch_list if c.program_name})[:30]
                codes = sorted({c.course_code for c in ch_list if c.course_code})[:80]
                titles = tuple(sorted({c.title for c in ch_list if c.title})[:12])
                kw_sources = [fid.replace("/", " ").replace("_", " ")]
                kw_sources.extend(titles)
                kw_sources.extend(c.headings for c in ch_list[:120] if c.headings)
                keywords = _extract_keywords(kw_sources, limit=40)
                auth_roles_seen = sorted({r for c in ch_list for r in c.auth_roles if r in role_set})
                rel_ids = tuple(
                    other
                    for other, _ in related_counts.get(fid, Counter()).most_common(6)
                    if other in all_authorized_folders and other != fid
                )
                # Only include mismatches whose document is in the authorized chunk set
                auth_paths = {c.rel_path for c in ch_list}
                scoped_mismatches = tuple(
                    m for m in self._mismatches_by_folder.get(fid, ())
                    if m.relative_path in auth_paths
                )
                profiles[fid] = FolderProfile(
                    folder_id=fid,
                    top_level_category=segs[0],
                    parent_folder_id=parent_id,
                    child_folder_ids=tuple(sorted(children_map.get(fid, ()))),
                    depth=len(segs) - 1,
                    display_name=segs[-1].replace("_", " ").title(),
                    chunk_count=len(ch_list),
                    document_count=len(docs),
                    allowed_roles=tuple(auth_roles_seen),
                    has_mixed_authorization=(fid in folder_has_unauthorized),
                    categories=tuple(cats[:20]),
                    document_types=tuple(dtypes[:20]),
                    academic_years=tuple(ays[:15]),
                    semesters=tuple(sems[:10]),
                    program_names=tuple(progs),
                    course_codes=tuple(codes),
                    keywords=keywords,
                    sample_titles=titles,
                    related_folder_ids=rel_ids,
                    metadata_mismatches=scoped_mismatches,
                )

            top_levels = tuple(sorted({p.top_level_category for p in profiles.values()}))
            view = AuthorizedFolderView(
                registry_version=self._metadata.registry_version,
                effective_role=eff,
                allowed_roles=resolved_roles,
                health=self._metadata.health,
                folders=profiles,
                top_level_folders=top_levels,
            )
            self._view_cache[cache_key] = view
            return view

    def get_entity_folder_associations(
        self,
        allowed_roles: Iterable[str],
    ) -> dict[str, tuple[str, ...]]:
        """Return authorized mapping from normalized entity keys (course code, faculty, programme) -> folder_ids."""
        resolved_roles = tuple(sorted({
            ("public" if str(r).strip().lower() == "guest" else str(r).strip().lower())
            for r in allowed_roles
            if str(r).strip()
        }))
        if not resolved_roles:
            return {}
        with self._lock:
            cached = self._entity_folder_cache.get(resolved_roles)
            if cached is not None:
                return cached
            role_set = frozenset(resolved_roles)
            assoc: dict[str, set[str]] = defaultdict(set)
            for ch in self._chunks:
                if not (ch.auth_roles and ch.auth_roles.intersection(role_set)):
                    continue
                if ch.course_code:
                    assoc[ch.course_code.lower()].add(ch.folder_id)
                if ch.faculty_name:
                    assoc[ch.faculty_name.lower()].add(ch.folder_id)
                if ch.program_name:
                    assoc[ch.program_name.lower()].add(ch.folder_id)
                if ch.title:
                    assoc[ch.title.lower()].add(ch.folder_id)
            frozen = {k: tuple(sorted(v)) for k, v in assoc.items()}
            self._entity_folder_cache[resolved_roles] = frozen
            return frozen
