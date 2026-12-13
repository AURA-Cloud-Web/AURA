"""
graph_lite.py — Zero-LLM, sub-2 MiB deterministic 2-hop entity graph for AURA Hybrid RAG.

Designed for Render free/starter constraints (512 MiB RAM, 0.1 CPU):
- Pure Python stdlib (no Neo4j, no NetworkX, no LLM extraction calls).
- Zero memory overhead when AURA_GRAPH_LITE_ENABLED=false (default); when
  enabled, loads `entity_graph.json` or builds lazily from `chunks_by_id`
  (~10 MB serialized JSON / ~3.3 s build on 26k chunks, <1 ms per query).
- Answers multi-hop campus queries that fail pure dense/BM25 search, e.g.:
    "Who teaches EL203 and what are their research areas?"
      seed: course:EL203 -> hop-1: faculty:X -> hop-2: faculty:X profile/research chunks
    "Which courses are taught by the AI Club faculty advisor?"
      seed: club:ai club -> hop-1: faculty:Y -> hop-2: course policy / timetable chunks
- Enforces the exact same authorization & academic_scope filters as BM25/dense.
"""
from __future__ import annotations

from collections import defaultdict
import json
import logging
import math
import os
from pathlib import Path
import re
from typing import Any, Iterable

logger = logging.getLogger(__name__)

# Entity types tracked as graph nodes
NODE_FIELD_MAP: dict[str, str] = {
    "faculty_name": "faculty",
    "alumni_name": "alumni",
    "course_code": "course",
    "program_name": "program",
    "event_name": "event",
}

_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2,4})[-\s]?(\d{3}[A-Z]?)\b")
_IGNORED_COURSE_PREFIXES = frozenset({"ISO", "PIN", "INR", "USD", "URL", "HTTP", "ROOM", "CEP", "LAB", "LT"})
_CLUB_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&\-]+(?:\s+[A-Z][A-Za-z0-9&\-]+){0,3}\s+(?:Club|Committee|Cell|Centre|Center|Lab|Society))\b"
)
_HONORIFIC_RE = re.compile(r"^(?:dr\.?|prof\.?|professor|mr\.?|ms\.?|mrs\.?)\s+", re.I)

# Hub nodes with very high document frequency (e.g. "btech ict" in 300 chunks)
# are down-weighted and skipped as 2-hop bridges so traversal stays precise.
DEFAULT_MAX_BRIDGE_DEGREE = 45
DEFAULT_MAX_NEIGHBORS_PER_NODE = 12


def graph_lite_enabled() -> bool:
    return os.getenv("AURA_GRAPH_LITE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def _canon(node_type: str, raw: str) -> str:
    val = " ".join(str(raw or "").strip().split())
    if not val:
        return ""
    if node_type == "course":
        val = re.sub(r"[\s\-]+", "", val).upper()
        return val if re.fullmatch(r"[A-Z]{2,4}\d{3}[A-Z]?", val) else ""
    if node_type in {"faculty", "alumni"}:
        val = _HONORIFIC_RE.sub("", val).strip()
    low = val.casefold()
    if len(low) < 3 or low in {"none", "null", "n/a", "general", "dau", "daiict", "da-iict"}:
        return ""
    return low


def make_node_id(node_type: str, raw: str) -> str:
    c = _canon(node_type, raw)
    return f"{node_type}:{c}" if c else ""


def _iter_str_values(raw: Any) -> Iterable[str]:
    if raw is None:
        return
    if isinstance(raw, str):
        # Handle cross-listed course codes like "IT314 / CS314"
        if "/" in raw and len(raw) < 60:
            for part in raw.split("/"):
                part = part.strip()
                if part:
                    yield part
        else:
            yield raw
    elif isinstance(raw, (list, tuple, set)):
        for item in raw:
            if item:
                yield from _iter_str_values(item)


def _extract_course_nodes(text: str) -> Iterable[str]:
    for prefix, num in _COURSE_CODE_RE.findall(text or ""):
        # Avoid false positives like "ISO 9001" or "PIN 382"
        if prefix in _IGNORED_COURSE_PREFIXES:
            continue
        nid = make_node_id("course", f"{prefix}{num}")
        if nid:
            yield nid


def extract_chunk_nodes(chunk: dict) -> set[str]:
    """Deterministically extract canonical typed entity nodes from a chunk."""
    nodes: set[str] = set()
    for field, node_type in NODE_FIELD_MAP.items():
        for val in _iter_str_values(chunk.get(field)):
            nid = make_node_id(node_type, val)
            if nid:
                nodes.add(nid)

    # Extract cross-referenced course codes from headings and body text
    text_blob = " ".join(
        str(chunk.get(k) or "") for k in ("title", "h1", "h2", "h3", "text")
    )
    nodes.update(_extract_course_nodes(text_blob))

    # Extract named clubs/committees/labs from each heading field independently
    # (joining fields would let the regex greedily span title + h1).
    for k in ("title", "h1", "h2", "h3"):
        val = str(chunk.get(k) or "").strip()
        if not val:
            continue
        for match in _CLUB_RE.findall(val):
            nid = make_node_id("org", match)
            if nid:
                nodes.add(nid)

    return nodes


def build_entity_graph(
    chunks: list[dict],
    output_path: Path | None = None,
    *,
    max_neighbors_per_node: int = DEFAULT_MAX_NEIGHBORS_PER_NODE,
) -> dict:
    """
    Build a compact co-occurrence entity graph from chunk metadata & text.

    Schema (compact JSON, typically < 1.5 MiB for 3k-5k chunks):
    {
      "version": 1,
      "node_chunks": { "course:IT314": ["cid1", "cid2", ...], ... },
      "edges": {
        "course:IT314": [["faculty:arpit rana", 0.84], ["program:b.tech. (ict)", 0.42]]
      },
      "aliases": { "arpit rana": "faculty:arpit rana", "it314": "course:IT314", ... }
    }
    """
    node_chunks: dict[str, list[str]] = defaultdict(list)
    node_doc_paths: dict[str, set[str]] = defaultdict(set)
    # Co-occurrence counts within the same chunk (strong) and same document (medium)
    edge_raw: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    doc_nodes: dict[str, set[str]] = defaultdict(set)

    for chunk in chunks:
        cid = chunk.get("chunk_id")
        if not cid:
            continue
        cnodes = sorted(extract_chunk_nodes(chunk))
        if not cnodes:
            continue
        rel_path = str(chunk.get("relative_path") or chunk.get("source_file") or "")
        for nid in cnodes:
            node_chunks[nid].append(cid)
            if rel_path:
                node_doc_paths[nid].add(rel_path)
                doc_nodes[rel_path].add(nid)

        # Same-chunk co-occurrence (weight = 1.0)
        # Skip overly dense directory/catalog chunks (> 15 entities) to avoid noisy cliques.
        if 2 <= len(cnodes) <= 15:
            for i in range(len(cnodes)):
                u = cnodes[i]
                u_type = u.split(":", 1)[0]
                for j in range(i + 1, len(cnodes)):
                    v = cnodes[j]
                    v_type = v.split(":", 1)[0]
                    # Prefer cross-type edges (faculty<->course, org<->faculty, course<->program)
                    w = 1.0 if u_type != v_type else 0.4
                    edge_raw[u][v] += w
                    edge_raw[v][u] += w

    # Same-document co-occurrence (weight = 0.35) for focused pages (<= 10 distinct entities)
    for rel_path, dnodes in doc_nodes.items():
        if not (2 <= len(dnodes) <= 10):
            continue
        ordered = sorted(dnodes)
        for i in range(len(ordered)):
            u = ordered[i]
            u_type = u.split(":", 1)[0]
            for j in range(i + 1, len(ordered)):
                v = ordered[j]
                v_type = v.split(":", 1)[0]
                if u_type == v_type:
                    continue
                edge_raw[u][v] += 0.35
                edge_raw[v][u] += 0.35

    # Normalize edge weights by log-degree (IDF-like damping) and prune to top-K neighbors
    edges: dict[str, list[list[Any]]] = {}
    for u, nbrs in edge_raw.items():
        u_deg = max(1, len(node_chunks[u]))
        scored = []
        for v, raw_w in nbrs.items():
            v_deg = max(1, len(node_chunks[v]))
            # Dampen hubs while keeping strong co-occurrence edges near 1.0
            norm = raw_w / math.sqrt(math.log2(2.0 + u_deg) * math.log2(2.0 + v_deg))
            scored.append((v, round(min(1.0, norm), 4)))
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        if scored:
            edges[u] = [[v, w] for v, w in scored[:max_neighbors_per_node]]

    # Build fast alias -> node_id lookup for query-time seed detection
    aliases: dict[str, str] = {}
    for nid in sorted(node_chunks):
        ntype, val = nid.split(":", 1)
        key = val.casefold()
        # Prefer faculty/course/org over generic event/program on collision
        if key not in aliases or ntype in {"faculty", "course", "org"}:
            aliases[key] = nid

    graph = {
        "version": 1,
        "node_chunks": {k: list(dict.fromkeys(v)) for k, v in node_chunks.items()},
        "edges": edges,
        "aliases": aliases,
    }

    if output_path is not None:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as handle:
            json.dump(graph, handle, ensure_ascii=False, separators=(",", ":"))
        logger.info(
            "Built entity_graph.json: %d nodes, %d directed edges -> %s",
            len(graph["node_chunks"]),
            sum(len(v) for v in graph["edges"].values()),
            output_path,
        )
    return graph


class GraphLiteRetriever:
    """
    Deterministic 2-hop graph retriever operating in < 2 ms per query.

    Usage:
        retriever = GraphLiteRetriever.from_bundle(artifact_dir, chunks_by_id)
        hits = retriever.retrieve(query, entities, allowed_roles=roles, academic_scope=scope)
    """

    def __init__(
        self,
        graph: dict,
        chunks_by_id: dict[str, dict],
        *,
        max_bridge_degree: int = DEFAULT_MAX_BRIDGE_DEGREE,
    ):
        self.node_chunks: dict[str, list[str]] = graph.get("node_chunks") or {}
        self.edges: dict[str, list[list[Any]]] = graph.get("edges") or {}
        self.aliases: dict[str, str] = graph.get("aliases") or {}
        self.chunks_by_id = chunks_by_id
        self.max_bridge_degree = max_bridge_degree
        # Pre-sort non-course multi-char aliases longest-first for fast substring matching
        self._scan_aliases = sorted(
            ((k, nid) for k, nid in self.aliases.items() if len(k) >= 4 and not nid.startswith("course:")),
            key=lambda kv: len(kv[0]),
            reverse=True,
        )

    @classmethod
    def from_bundle(cls, artifact_dir: Path, chunks_by_id: dict[str, dict]) -> "GraphLiteRetriever":
        graph_path = Path(artifact_dir) / "entity_graph.json"
        if graph_path.is_file():
            try:
                graph = json.loads(graph_path.read_text(encoding="utf-8"))
                return cls(graph, chunks_by_id)
            except Exception as exc:
                logger.warning("Failed to load entity_graph.json (%s); rebuilding in memory.", exc)
        # Fallback: build deterministically in memory (~30-50 ms for 3k chunks)
        graph = build_entity_graph(list(chunks_by_id.values()), output_path=None)
        return cls(graph, chunks_by_id)

    def detect_seed_nodes(self, query: str, entities: dict | None = None) -> list[str]:
        """Resolve seed graph nodes from planner entities + deterministic query scan."""
        seeds: list[str] = []
        seen: set[str] = set()

        def _add(nid: str):
            if nid and nid in self.node_chunks and nid not in seen:
                seen.add(nid)
                seeds.append(nid)

        # 1. Planner-extracted entities
        for field, node_type in NODE_FIELD_MAP.items():
            raw = (entities or {}).get(field)
            for val in _iter_str_values(raw):
                _add(make_node_id(node_type, val))

        # 2. Course codes in raw query text
        for nid in _extract_course_nodes(query or ""):
            _add(nid)

        # 3. Known entity aliases in query text (whole-word boundary match)
        q_norm = " ".join((query or "").casefold().split())
        if q_norm:
            for alias, nid in self._scan_aliases:
                if alias in q_norm and re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", q_norm):
                    _add(nid)
                    if len(seeds) >= 6:
                        break
        return seeds

    @staticmethod
    def _is_permitted(chunk: dict, allowed_roles: list[str] | None, academic_scope: Any = None) -> bool:
        if allowed_roles is not None:
            labels = chunk.get("authorization") or []
            if isinstance(labels, str):
                labels = [labels]
            norm_labels = {"public" if r == "guest" else r for r in labels}
            if not norm_labels.intersection(allowed_roles):
                return False
        if academic_scope is not None:
            checker = getattr(academic_scope, "document_is_eligible", None)
            if callable(checker):
                if not checker(chunk):
                    return False
            else:
                scope_type = chunk.get("applicability_scope")
                if scope_type in {"curriculum", "programme"}:
                    chunk_prog = chunk.get("programme_id")
                    user_prog = getattr(academic_scope, "programme_id", None)
                    if chunk_prog and user_prog and chunk_prog != user_prog:
                        return False
        return True

    def retrieve(
        self,
        query: str,
        entities: dict | None = None,
        *,
        allowed_roles: list[str] | None = None,
        academic_scope: Any = None,
        max_hop1_per_seed: int = 6,
        max_hop2_per_seed: int = 6,
        max_total: int = 18,
    ) -> list[dict]:
        """
        Perform 1-hop + 2-hop graph retrieval.

        Returns chunk candidates formatted identically to EntityRetriever / BM25Retriever,
        tagged with `graph_hop` (1 or 2) and `graph_path` for observability/debugging.
        """
        seeds = self.detect_seed_nodes(query, entities)
        if not seeds:
            return []

        best_by_id: dict[str, dict] = {}

        def _record(cid: str, score: float, hop: int, path: str):
            chunk = self.chunks_by_id.get(cid)
            if chunk is None or not self._is_permitted(chunk, allowed_roles, academic_scope):
                return
            existing = best_by_id.get(cid)
            if existing is None or score > existing["graph_score"]:
                best_by_id[cid] = {
                    "id": cid,
                    "score": score,
                    "graph_score": score,
                    "graph_hop": hop,
                    "graph_path": path,
                    "entity_match": hop == 1,
                    "metadata": chunk,
                }

        for seed in seeds:
            # Hop 1: direct chunks of seed entity (count only permitted chunks toward cap)
            hop1_cids = self.node_chunks.get(seed, [])
            added_hop1 = 0
            for cid in hop1_cids:
                chunk = self.chunks_by_id.get(cid)
                if chunk is None or not self._is_permitted(chunk, allowed_roles, academic_scope):
                    continue
                _record(cid, 1.0, 1, seed)
                added_hop1 += 1
                if added_hop1 >= max_hop1_per_seed:
                    break

            # Skip expanding through ultra-broad hub nodes (e.g. a programme appearing in 200 chunks)
            if len(hop1_cids) > self.max_bridge_degree:
                continue

            # Hop 2: traverse top weighted edges to connected entities
            added_hop2 = 0
            for neighbor, edge_weight in self.edges.get(seed, []):
                if added_hop2 >= max_hop2_per_seed:
                    break
                nbr_cids = self.node_chunks.get(neighbor, [])
                # Skip ultra-broad neighbor hubs too unless edge is very strong
                if len(nbr_cids) > self.max_bridge_degree and edge_weight < 0.7:
                    continue
                hop2_score = round(0.65 * float(edge_weight), 4)
                added_for_nbr = 0
                for cid in nbr_cids:
                    if cid in best_by_id:
                        continue
                    chunk = self.chunks_by_id.get(cid)
                    if chunk is None or not self._is_permitted(chunk, allowed_roles, academic_scope):
                        continue
                    _record(cid, hop2_score, 2, f"{seed} -> {neighbor}")
                    added_for_nbr += 1
                    added_hop2 += 1
                    if added_for_nbr >= 3 or added_hop2 >= max_hop2_per_seed:
                        break

        ranked = sorted(
            best_by_id.values(),
            key=lambda item: (item["graph_score"], -item["graph_hop"]),
            reverse=True,
        )
        return ranked[:max_total]
