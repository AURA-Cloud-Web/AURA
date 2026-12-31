from pipeline.retrieval.course_codes import offering_term, prefer_course_offerings, slot_assignment, teaching_assignment
from pipeline.retrieval.query_planner import QueryPlanner
from pipeline.retrieval.retriever import Retriever
from pipeline.retrieval.reranker import Reranker
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.entity_retriever import EntityRetriever
from pipeline.retrieval.graph_lite import GraphLiteRetriever, graph_lite_enabled
from pipeline.retrieval.rbac import get_allowed_roles
from institution_resolver import get_institution_resolver

import os
import re
import math
import logging
from pipeline.india_time import now_ist
from pipeline.text_gaps import tidy_question
from .relevance import quality_guards_enabled, subject_supported

logger = logging.getLogger(__name__)

RECENCY_INTENT_RE = re.compile(
    r"\b(latest|newest|most recent|most up[- ]to[- ]date|up[- ]to[- ]date|"
    r"this semester|current semester|this year|current year|currently|"
    r"upcoming|recently updated|"
    r"new (?:schedule|timetable|syllabus|curriculum|policy|rules|circular|"
    r"notice|semester|calendar))\b",
    re.IGNORECASE,
)

# Canonical program_name for the ICT-CS specialisation. Matches the title the
# corpus uses on the programmes-of-study page ("B.Tech. (Honours) in ICT with
# minor in Computational Science"), which is what ingestion writes into
# program_name for that document.
ICT_CS_PROGRAM_NAME = "B.Tech. (Honours) in ICT with minor in Computational Science"

# branch_id values, as derived by api.academic_scope_persist, mapped to the
# canonical program_name that identifies that branch's own documents. Used to
# widen — never narrow — the program entity inferred from a student's scope.
BRANCH_PROGRAM_NAMES = {
    "ict-cs": ICT_CS_PROGRAM_NAME,
}

# Stage-1 rerank pool cap. Cross-encoding the full merged pool (50 dense +
# 20 BM25 + up to 24 entity chunks ≈ 60-90 pairs) dominates retrieval latency
# — especially on the CPU fallback path — while stage 2 only ever consumes
# the top ~18. See _trim_stage1_pool for how entity-matched chunks are kept.
STAGE1_RERANK_POOL_CAP = max(1, int(os.getenv("AURA_CANDIDATE_TOP_K", os.getenv("STAGE1_RERANK_POOL_CAP", "30"))))

# Minimum cross-encoder relevance (sigmoid of the bge-reranker logit) for a
# chunk to reach the answer model. When nothing clears it, AURA says it could
# not find the information instead of answering from unrelated text.
MIN_RELEVANCE_SCORE = float(os.getenv("AURA_MIN_RELEVANCE_SCORE", "0.02"))

# Relative cut: after the absolute floor, a chunk must also reach this fraction
# of the BEST chunk's relevance probability. A lone strong match (p=0.95) then
# no longer drags four barely-related chunks (p=0.03) into the prompt, which is
# what caused wrong-document citations and blended answers. Complete-list
# queries legitimately need many moderately-scored chunks, so they use a much
# looser ratio. Set to 0 to restore the old absolute-only behaviour.
RELATIVE_RELEVANCE_RATIO = float(os.getenv("AURA_RELATIVE_RELEVANCE_RATIO", "0.08"))
LIST_RELATIVE_RELEVANCE_RATIO = float(os.getenv("AURA_LIST_RELATIVE_RELEVANCE_RATIO", "0.03"))

# Chunks handed to the answer model for an ordinary single question.
FINAL_TOP_K = int(os.getenv("AURA_FINAL_TOP_K", "5"))
# Per-question chunk cap when one message carries several questions. The token
# budget is shared, so this stays small; complete-list questions are exempt.
MULTI_PER_QUESTION_TOP_K = int(os.getenv("AURA_MULTI_PER_QUESTION_TOP_K", "4"))

# Retrieval intents for which the student's own programme is a useful
# retrieval signal.
PROGRAMME_INTENTS = frozenset({"program_curriculum", "program_overview", "program_eligibility"})

# Speculative-retrieval gate: the plan fields that decide use_speculative
# aren't known until the planner LLM returns, so this is a conservative
# upper-bound heuristic. Long or comparison/enumeration queries almost always
# produce entities or decomposition, so their speculative retrieval would be
# discarded — while still consuming node4 embed/rerank slots and worsening
# 503 contention for the retrieval that IS used.
SPECULATIVE_MAX_QUERY_WORDS = 12
SPECULATION_BLOCKERS_RE = re.compile(
    r"\b(?:compare|comparison|versus|vs\.?|difference(?:s)? between|"
    r"list all|and)(?=\W|$)",
    re.IGNORECASE,
)

# Which profile section each requested detail is in, to spot a two-part question.
_PROFILE_FIELDS = tuple((label, re.compile(rf"\b(?:{words})\b")) for label, words in (
    ("Contact Information", r"e-?mail|contact|phone|number|office|room|cabin"),
    ("Education", r"ph\.?\s*d|doctorate|education"),
    ("Specialization", r"research|areas?|interests?|speciali[sz]ations?"),
    ("Courses", r"courses?|teach(?:es)?|publications?"),
))


class RetrievalPipeline:

    def __init__(self):

        self.planner = QueryPlanner()

        self.retriever = Retriever()

        self.reranker = Reranker()

        self.builder = ContextBuilder()

        from pipeline.retrieval.query_rewriter import QueryRewriter
        self.rewriter = QueryRewriter()

        from pipeline.llm_context import ContextThreadPoolExecutor as ThreadPoolExecutor
        # planner + speculative retrieval per question. Sized for several
        # concurrent questions; the tasks are I/O bound (HTTP to the LLM providers / Pinecone).
        #
        # This pool and _multi_executor() (below) MUST stay separate. Each
        # worker thread of _multi_executor() runs one question's whole
        # _search_context() end to end, which itself submits to THIS pool
        # and blocks on the result (see the planner/speculative-retrieval
        # calls further down). If both used the same bounded pool, enough
        # concurrent questions would fill it entirely with workers that are
        # each waiting on a sub-task with no free worker left to run it —
        # a self-deadlock. Give each its own env-tunable size instead of
        # "simplifying" this into one shared pool.
        self.executor = ThreadPoolExecutor(
            max_workers=max(2, int(os.getenv("AURA_RETRIEVAL_WORKERS", "4")))
        )

        # Shared: load metadata.json once for both faculty fuzzy-matching
        # and entity-based retrieval (professor's algorithm).
        import json
        from pathlib import Path
        from .artifacts import artifact_dir
        metadata_path = artifact_dir() / "metadata.json"

        # ── Faculty fuzzy matching ────────────────────────────────────────
        self.faculty_names = []
        self.faculty_names_lower = []
        self.faculty_names_map = {}
        self.faculty_initials_map = {}
        self.faculty_initials_choices = {}
        chunks = None
        share_metadata = os.getenv("AURA_SHARE_RETRIEVAL_METADATA", "false").lower() == "true"
        if share_metadata:
            chunks = getattr(self.retriever.bm25, "chunks", None)
        if metadata_path.exists():
            try:
                if chunks is None:
                    with open(metadata_path, "r", encoding="utf-8") as f:
                        chunks = json.load(f)
                raw_faculty = set()
                for chunk in chunks:
                    fn = chunk.get("faculty_name")
                    if isinstance(fn, str) and fn.strip():
                        raw_faculty.add(fn.strip())
                    elif isinstance(fn, list):
                        for item in fn:
                            if isinstance(item, str) and item.strip():
                                raw_faculty.add(item.strip())
                self.faculty_names = sorted(list(raw_faculty))
                self.faculty_names_lower = [n.lower() for n in self.faculty_names]
                self.faculty_names_map = {n.lower(): n for n in self.faculty_names}
                logger.info("Loaded %d unique faculty names for fuzzy matching.", len(self.faculty_names))
                from .query_planner import seed_course_name_index
                seed_course_name_index(chunks, metadata_path)
            except Exception as e:
                logger.warning("Failed to load faculty names from metadata.json: %s", e)
        else:
            logger.warning("metadata.json not found at %s. Checking fallback config.", metadata_path)

        if not self.faculty_names:
            config_path = Path(__file__).resolve().parent.parent / "config.json"
            if config_path.exists():
                try:
                    with open(config_path, "r", encoding="utf-8") as f:
                        cfg = json.load(f)
                    fl = cfg.get("faculty_list", [])
                    if fl:
                        self.faculty_names = sorted(list(set(f.strip() for f in fl if isinstance(f, str) and f.strip())))
                        self.faculty_names_lower = [n.lower() for n in self.faculty_names]
                        self.faculty_names_map = {n.lower(): n for n in self.faculty_names}
                        logger.info("Loaded %d faculty names from config.json fallback.", len(self.faculty_names))
                except Exception as e:
                    logger.warning("Failed to load faculty from config.json: %s", e)

        # Build faculty initials mapping from abbreviations file and names
        try:
            abbrev_path = Path(__file__).resolve().parents[4] / "data" / "faculty" / "faculty_name_abbreviations_raw.txt"
            if abbrev_path.exists():
                with open(abbrev_path, "r", encoding="utf-8") as f:
                    for line in f:
                        m = re.search(r"^(.+?)\s*\(([A-Za-z0-9]+)\)", line.strip())
                        if m:
                            raw_n, init = m.group(1).strip().lstrip("\x0c"), m.group(2).strip().upper()
                            if init and init != "VF":
                                self.faculty_initials_map[init] = raw_n

            official_initials = dict(self.faculty_initials_map)
            for fn in self.faculty_names:
                tokens = [w for w in re.split(r"[\s\-]+", fn) if w and w[0].isalpha()]
                if len(tokens) >= 2:
                    i2 = (tokens[0][0] + tokens[-1][0]).upper()
                    if i2 not in self.faculty_initials_map:
                        self.faculty_initials_map[i2] = fn
                    if len(tokens) >= 3:
                        i3 = "".join(w[0] for w in tokens).upper()
                        if i3 not in self.faculty_initials_map:
                            self.faculty_initials_map[i3] = fn

            # Known canonical initials
            WELL_KNOWN_INITIALS = {
                "PM": "Prasenjit Majumder",
            }
            for k, v in WELL_KNOWN_INITIALS.items():
                self.faculty_initials_map[k] = v
            from .folder_planner import build_initials_choices
            self.faculty_initials_choices = build_initials_choices(
                {**official_initials, **WELL_KNOWN_INITIALS}, self.faculty_names)
        except Exception as e:
            logger.warning("Failed to build faculty initials map: %s", e)

        # ── Entity-based retrieval (professor's algorithm) ─────────────────
        # Chunks → Triples → Entity → Chunk Pool
        # Loads entity_index.json built by build_entity_index.py.
        # Gracefully disabled if the index or metadata file is absent.
        if metadata_path.exists():
            try:
                self.entity_retriever = EntityRetriever(
                    str(metadata_path),
                    chunks=chunks if share_metadata else None,
                )
                logger.info("EntityRetriever initialised successfully.")
            except Exception as e:
                logger.warning(
                    "EntityRetriever failed to initialise: %s. "
                    "Entity-based retrieval disabled.",
                    e,
                )
                self.entity_retriever = None
        else:
            logger.warning(
                "metadata.json not found — EntityRetriever disabled."
            )
            self.entity_retriever = None

        self.graph_retriever = None
        if graph_lite_enabled():
            chunks_by_id = getattr(self.entity_retriever, "_chunk_map", None)
            if not chunks_by_id and self.retriever.bm25 and hasattr(self.retriever.bm25, "chunks"):
                chunks_by_id = {
                    c["chunk_id"]: c
                    for c in self.retriever.bm25.chunks
                    if c.get("chunk_id")
                }
            if chunks_by_id:
                try:
                    self.graph_retriever = GraphLiteRetriever.from_bundle(
                        metadata_path.parent, chunks_by_id
                    )
                    logger.info("GraphLiteRetriever initialised successfully.")
                except Exception as e:
                    logger.warning("GraphLiteRetriever failed to initialise: %s", e)

        # Build local index mapping coordinate keys to raw chunks for adjacent chunk expansion
        self.chunk_by_coordinate = {}
        if self.retriever.bm25 and hasattr(self.retriever.bm25, "chunks"):
            for chunk in self.retriever.bm25.chunks:
                doc_id = chunk.get("document_id")
                chunk_idx = chunk.get("chunk_index")
                if doc_id and chunk_idx is not None:
                    self.chunk_by_coordinate[(doc_id, int(chunk_idx))] = chunk

    PROGRAM_ALIASES = {

        "ict": "B.Tech. (ICT)",
        "btech ict": "B.Tech. (ICT)",
        "b.tech ict": "B.Tech. (ICT)",
        "b.tech. ict": "B.Tech. (ICT)",
        "b.tech. (ict)": "B.Tech. (ICT)",

        # CHAT-02: ICT-CS is a specialisation of B.Tech. (ICT), not a separate
        # programme (see academic_scope_persist and the ingestion extractor).
        # It gets its own canonical program_name so ICT-CS-specific documents
        # can be preferentially matched, while the academic-scope filter still
        # admits generic btech-ict material for an ICT-CS student.
        "ict cs": ICT_CS_PROGRAM_NAME,
        "ictcs": ICT_CS_PROGRAM_NAME,
        "btech ict cs": ICT_CS_PROGRAM_NAME,
        "b tech ict cs": ICT_CS_PROGRAM_NAME,
        "ict honours": ICT_CS_PROGRAM_NAME,
        "honours ict": ICT_CS_PROGRAM_NAME,
        "btech honours ict": ICT_CS_PROGRAM_NAME,
        "btech honours in ict": ICT_CS_PROGRAM_NAME,
        "ict with minor in computational science": ICT_CS_PROGRAM_NAME,
        "btech honours in ict with minor in computational science": ICT_CS_PROGRAM_NAME,
        "computational science": ICT_CS_PROGRAM_NAME,
        "ict computational science": ICT_CS_PROGRAM_NAME,

        "csai": "B.Tech. (CS and AI)",
        "cs ai": "B.Tech. (CS and AI)",
        "btech csai": "B.Tech. (CS and AI)",
        "b.tech csai": "B.Tech. (CS and AI)",
        "b.tech. (cs and ai)": "B.Tech. (CS and AI)",
        "btech cs and ai": "B.Tech. (CS and AI)",

        "ece": "B.Tech. (ECE-AI)",
        "ece ai": "B.Tech. (ECE-AI)",
        "btech ece": "B.Tech. (ECE-AI)",
        "b.tech. (ece-ai)": "B.Tech. (ECE-AI)",
        "btech ece ai": "B.Tech. (ECE-AI)",

        "evd": "B.Tech. (EVD)",
        "btech evd": "B.Tech. (EVD)",

        "mnc": "B.Tech. (MnC)",
        "btech mnc": "B.Tech. (MnC)",

        "msc it": "M.Sc. (IT)",
        "m.sc. it": "M.Sc. (IT)",
        "it": "M.Sc. (IT)",

        "msc data science": "M.Sc. (Data Science)",
        "m.sc data science": "M.Sc. (Data Science)",
        "data science": "M.Sc. (Data Science)",
        "ds": "M.Sc. (Data Science)",

        "msc agriculture analytics": "M.Sc. (Agriculture Analytics)",
        "m.sc agriculture analytics": "M.Sc. (Agriculture Analytics)",
        "agriculture analytics": "M.Sc. (Agriculture Analytics)",
        "aa": "M.Sc. (Agriculture Analytics)",

        "mtech ict": "M.Tech. (ICT)",
        "m.tech ict": "M.Tech. (ICT)",

        "phd": "Ph.D.",
        "ph.d": "Ph.D.",

        # Fix RP3: BS-MS dual degree programs were entirely missing from
        # PROGRAM_ALIASES, so "fee for BS-MS" / "BS-MS admissions" queries
        # produced no program_name entity → no metadata filter → noisy retrieval.
        "bs ms": "BS-MS (Data Science & Artificial Intelligence)",
        "bs-ms": "BS-MS (Data Science & Artificial Intelligence)",
        "bs ms ds ai": "BS-MS (Data Science & Artificial Intelligence)",
        "bs ms data science": "BS-MS (Data Science & Artificial Intelligence)",
        "bs ms dsai": "BS-MS (Data Science & Artificial Intelligence)",
        "bs ms artificial intelligence": "BS-MS (Data Science & Artificial Intelligence)",
        "bs ms it": "BS-MS (Information Technology)",
        "bs ms information technology": "BS-MS (Information Technology)",

        # MDes variants
        "mdes": "M.Des.",
        "m des": "M.Des.",
        "m.des": "M.Des.",
        "mdes cd": "M.Des. (CD)",
        "mdes iuxd": "M.Des. (IUxD)",
        "m.des. cd": "M.Des. (CD)",
        "m.des. iuxd": "M.Des. (IUxD)",
        "design": "M.Des.",

        # MTech EC
        "mtech ec": "M.Tech. (EC)",
        "m.tech ec": "M.Tech. (EC)",
        "mtech ece": "M.Tech. (EC)",

        # MTech CS ML
        "mtech cs ml": "M.Tech. (CS and ML)",
        "mtech cs": "M.Tech. (CS and ML)",
        "mtech ml": "M.Tech. (CS and ML)",

        # Fix AL1: bare "mtech"/"m.tech" without specialization suffix is a valid
        # query term (e.g. "what is the M.Tech fee?"). Previously normalized to
        # "mtech" → alias miss → filter skipped → top_k stays at 5 → answer buried.
        # Map to a sentinel "M.Tech." so the alias hit triggers the top_k boost.
        "mtech": "M.Tech.",
        "m tech": "M.Tech.",

        # MSc IT variants
        "m.sc it": "M.Sc. (IT)",
        "msc information technology": "M.Sc. (IT)",

        # BTech with full spellings
        "b tech ict": "B.Tech. (ICT)",
        "b tech csai": "B.Tech. (CS and AI)",
        "b tech ece": "B.Tech. (ECE-AI)",
        "b tech evd": "B.Tech. (EVD)",
        "b tech mnc": "B.Tech. (MnC)",
        "computer science and artificial intelligence": "B.Tech. (CS and AI)",
        "electronics and communication": "B.Tech. (ECE-AI)",
        "mathematics and computing": "B.Tech. (MnC)",

        # Fix AL1 (cont.): bare program abbreviations used when no specialization given
        "btech": "B.Tech.",
        "b tech": "B.Tech.",
        "msc": "M.Sc.",
        "m sc": "M.Sc.",
        "phd regular": "Ph.D.",
        "phd part time": "Ph.D.",
        "doctoral": "Ph.D."
    }

    BROAD_PROGRAM_SENTINELS = {
        "M.Tech.", "B.Tech.", "M.Sc.", "M.Des.", "Ph.D."
    }
    
    def _expand_semesters(self, query):
        arabic_to_roman = {
            "1": "I", "2": "II", "3": "III", "4": "IV",
            "5": "V", "6": "VI", "7": "VII", "8": "VIII"
        }
        roman_to_arabic = {v: k for k, v in arabic_to_roman.items()}
        
        # Expand Arabic to Roman, e.g. "semester 1" -> "semester 1 (semester I)"
        for num, roman in arabic_to_roman.items():
            pattern_sem = rf"\b(semester|sem)\s*[-_]?\s*{num}\b"
            if re.search(pattern_sem, query, re.IGNORECASE):
                query = re.sub(pattern_sem, f"\\1 {num} (\\1 {roman})", query, flags=re.IGNORECASE)
                
        # Expand Roman to Arabic, e.g. "semester I" -> "semester I (semester 1)"
        # Use negative lookahead (?!\)) to prevent matching roman numerals inside the newly created (semester I) parentheticals
        for roman in sorted(roman_to_arabic.keys(), key=len, reverse=True):
            num = roman_to_arabic[roman]
            pattern_sem = rf"\b(semester|sem)\s*[-_]?\s*{roman}\b(?!\))"
            if re.search(pattern_sem, query, re.IGNORECASE):
                query = re.sub(pattern_sem, f"\\1 {roman} (\\1 {num})", query, flags=re.IGNORECASE)
                
        return query

    @staticmethod
    def _canonical_semester_values(semester_raw):
        if not semester_raw:
            return []
        sem_str = str(semester_raw).strip()
        arabic_to_roman = {
            "1": "I", "2": "II", "3": "III", "4": "IV",
            "5": "V", "6": "VI", "7": "VII", "8": "VIII"
        }
        roman_to_arabic = {v: k for k, v in arabic_to_roman.items()}
        m_digit = re.search(r"\b([1-8])\b", sem_str)
        m_roman = re.search(r"\b(VIII|VII|VI|V|IV|III|II|I)\b", sem_str, re.IGNORECASE)
        digit = m_digit.group(1) if m_digit else None
        roman = m_roman.group(1).upper() if m_roman else None
        if not digit and roman:
            digit = roman_to_arabic.get(roman)
        elif digit and not roman:
            roman = arabic_to_roman.get(digit)
        variants = []
        if roman:
            variants.extend([f"Semester {roman}", roman])
        if digit:
            variants.extend([f"Semester {digit}", f"Sem {digit}", digit])
        seen = set()
        out = []
        for v in variants:
            if v not in seen:
                seen.add(v)
                out.append(v)
        return out or [sem_str]

    def _build_metadata_filter(
        self,
        plan,
        query=None
    ):
        """Build an entity-priority metadata filter dictionary from planner entities when entity_confidence >= 0.80."""
        entity_confidence = plan.get("entity_confidence", 1.0) if isinstance(plan, dict) else 1.0
        if entity_confidence < 0.80:
            return None

        entities = plan.get("entities", {}) if isinstance(plan, dict) else {}
        if not entities:
            return None

        def _make_clause(field, raw_val):
            if not raw_val:
                return None
            if field == "program_name":
                if isinstance(raw_val, list):
                    progs = [p for p in (self._canonical_program_name(item) for item in raw_val) if p]
                    val = progs if progs else raw_val
                else:
                    canonical_prog = self._canonical_program_name(raw_val)
                    val = [canonical_prog] if canonical_prog else [raw_val]
            elif field == "semester":
                if isinstance(raw_val, list):
                    sem_vals = []
                    for item in raw_val:
                        sem_vals.extend(self._canonical_semester_values(item))
                    val = sorted(list(set(sem_vals))) if sem_vals else raw_val
                else:
                    sem_vals = self._canonical_semester_values(raw_val)
                    val = sem_vals if sem_vals else [raw_val]
            else:
                val = raw_val

            if isinstance(val, (list, tuple, set)):
                val_list = [str(x).strip() for x in val if x and str(x).strip()]
                if val_list:
                    return {field: {"$in": sorted(list(set(val_list)))}}
            else:
                s_val = str(val).strip()
                if s_val:
                    return {field: {"$in": [s_val]}}
            return None

        # Priority 1: course_code (highest specificity)
        if entities.get("course_code"):
            clause = _make_clause("course_code", entities.get("course_code"))
            if clause:
                return clause

        # Priority 2: faculty_name
        if entities.get("faculty_name"):
            clause = _make_clause("faculty_name", entities.get("faculty_name"))
            if clause:
                return clause

        # Priority 3: event_name (+ optional semester)
        if entities.get("event_name"):
            clauses = []
            ev_clause = _make_clause("event_name", entities.get("event_name"))
            if ev_clause:
                clauses.append(ev_clause)
                if entities.get("semester"):
                    sem_clause = _make_clause("semester", entities.get("semester"))
                    if sem_clause:
                        clauses.append(sem_clause)
                return clauses[0] if len(clauses) == 1 else {"$and": clauses}

        # Priority 4: program_name (+ optional semester)
        if entities.get("program_name"):
            clauses = []
            prog_clause = _make_clause("program_name", entities.get("program_name"))
            if prog_clause:
                clauses.append(prog_clause)
                if entities.get("semester"):
                    sem_clause = _make_clause("semester", entities.get("semester"))
                    if sem_clause:
                        clauses.append(sem_clause)
                return clauses[0] if len(clauses) == 1 else {"$and": clauses}

        # Priority 5: semester only
        if entities.get("semester"):
            clause = _make_clause("semester", entities.get("semester"))
            if clause:
                return clause

        return None

    def _recency_filter(self, plan, query):
        """
        Issue 2 fix: turn "latest/current/this semester"-type queries into a
        hard `document_year >= threshold` filter sent to the vector DB,
        instead of relying only on the reranker's soft temporal_boost.

        An explicit rule_year entity (e.g. "under the 2022-23 PhD rules")
        means the user named a specific — possibly non-current — year on
        purpose, so it always wins over the generic "latest" heuristic and
        no hard filter is applied.

        threshold = current_year - 1 rather than exactly current_year: chunk
        document_year is the *start* year of an academic-year label (e.g.
        "2025-26" -> 2025), so a query made partway into 2026 about "this
        semester" can legitimately hit a chunk tagged 2025. Using a 1-year
        tolerance window avoids punishing that labeling convention while
        still hard-excluding anything older.
        """
        entities = plan.get("entities", {}) if isinstance(plan, dict) else {}
        if entities.get("rule_year"):
            return None
        if not RECENCY_INTENT_RE.search(query or ""):
            return None
        threshold = now_ist().year - 1
        return {"document_year": {"$gte": threshold}}

    def _scatter_gather_filter(self, plan, query):
        """
        Fix for Issue 4: Poor Scatter-Gather Retrieval (Top-K Truncation).
        When the user asks broad listing queries (e.g., 'What programs are offered?' 
        or 'Who is doing research in NLP?'), vector search top-K will truncate lists.
        By emitting a hard metadata filter, we can retrieve exactly the overview/list chunks.
        """
        q_lower = (query or "").lower()

        # Broad Program listing queries. Matches on the *shape* of the
        # question (asking about "program(s)"/"degree(s)"/"course(s)" DAU
        # "offers"/"has"/"provides", or a bare "list ... programs"), not on
        # any specific program's name — so it applies uniformly to every
        # program_list-tagged doc (UG, PG, dual-degree, doctoral) and never
        # needs updating when a program is added, renamed, or removed.
        _PROGRAM_NOUN_RE = (r"program(?:me)?s?|degrees?|courses?" if quality_guards_enabled()
                            else r"programs?|degrees?|courses?")
        _OFFER_VERB_RE = r"offer|offers|offered|offering|provide|provides|has|have|available"
        is_broad_program_listing = bool(
            re.search(rf"\b({_PROGRAM_NOUN_RE})\b.*\b({_OFFER_VERB_RE})\b", q_lower)
            or re.search(rf"\b({_OFFER_VERB_RE})\b.*\b({_PROGRAM_NOUN_RE})\b", q_lower)
            or re.search(rf"\blist\b.*\b({_PROGRAM_NOUN_RE})\b", q_lower)
            or re.search(rf"\btypes? of\b.*\b({_PROGRAM_NOUN_RE})\b", q_lower)
            or re.search(rf"\bwhich\b.*\b({_PROGRAM_NOUN_RE})\b", q_lower)
            or re.search(rf"\ball\b.*\b({_PROGRAM_NOUN_RE})\b", q_lower)
        )
        named_curriculum = False
        if is_broad_program_listing and isinstance(plan, dict) and plan.get("retrieval_intent") == "program_curriculum":
            raw_program = plan.get("entities", {}).get("program_name")
            if isinstance(raw_program, str):
                program = self._canonical_program_name(raw_program)
                named_curriculum = bool(program and program not in self.BROAD_PROGRAM_SENTINELS)
        if is_broad_program_listing and not named_curriculum:
            return {"category": {"$in": ["program_list"]}}
            
        # Broad Research Domain listing queries
        # If the planner extracted a research domain or we detect domain keywords
        # (Assuming research queries have intent = 'research' or 'faculty')
        intent = plan.get("intent") if isinstance(plan, dict) else None
        if intent in ("research", "faculty"):
            if "research in " in q_lower or "working on " in q_lower or "who does" in q_lower:
                # In a robust implementation we'd check if an extracted research_domain entity exists,
                # but since we didn't add it to the planner schema, we just rely on the LLM's keyword matching
                pass
                
        return None

    @staticmethod
    def _combine_filters(*filters):
        active = [item for item in filters if item]
        if not active:
            return None
        return active[0] if len(active) == 1 else {"$and": active}

    @staticmethod
    def _academic_scope_filter(academic_scope):
        if academic_scope is None:
            return None
        scoped = {
            "$and": [
                {"applicability_scope": {"$in": ["programme", "curriculum"]}},
                {"programme_id": {"$eq": academic_scope.programme_id}},
                {"degree_level": {"$eq": academic_scope.degree_level}},
                {"admission_year_from": {"$lte": academic_scope.admission_year}},
                {"admission_year_to": {"$gte": academic_scope.admission_year}},
            ]
        }
        # Course documents (structure, catalog, per-course policy) are public
        # course-catalog information: a signed-in student may look up any
        # course, exactly as a signed-out guest can, so they are admitted
        # unconditionally rather than gated by registered_course_codes. They
        # are keyed by course_code, not by programme_id/degree_level/
        # admission_year (they never populate those fields — the same course is
        # often shared across programmes), so they need their own clause
        # instead of being forced through the programme/curriculum clause
        # above, which they can never satisfy.
        or_clauses = [
            {"applicability_scope": {"$eq": "global"}},
            {"applicability_scope": {"$eq": "course"}},
            scoped,
        ]

        for programme, branch in getattr(academic_scope, "named_programmes", ()):
            or_clauses.append({"$and": [
                {"authorization": {"$in": ["public"]}},
                {"applicability_scope": {"$in": ["programme", "curriculum"]}},
                {"programme_id": {"$eq": programme}},
                *([{"branch_id": {"$eq": branch}}] if branch else []),
            ]})

        # A missing branch on a document means programme-wide applicability;
        # branch equality is enforced by the post-retrieval predicate when a
        # document declares one, without excluding those programme-wide docs.
        return {"$or": or_clauses}

    @staticmethod
    def _requires_academic_scope(plan: dict) -> bool:
        # Bug fix (RAG_Detailed_Report Aug 2026 -- Q1-Q9 all abstaining with
        # "I don't have your academic programme details on file yet..." on
        # plain university-wide policy questions like "minimum attendance
        # requirement", "what does a DX grade mean", "who maintains
        # attendance records"): this used to fire for ANY category=="academics"
        # plan regardless of retrieval_intent, which is far broader than the
        # documented intent just above (see the abstention call site's own
        # comment: "Abstain only for personal/'my programme' curriculum
        # questions"). Universal rules/policy-version lookups apply
        # identically to every student and don't need the asker's own
        # programme/branch/year resolved -- only genuine "my programme's
        # curriculum" lookups do. Named-programme/course questions still
        # bypass this via _has_explicit_programme_context below regardless.
        return plan.get("retrieval_intent") in {"program_curriculum", "program_overview"}

    # Matches explicit programme abbreviations, year ordinals, or semester
    # numbers in the raw query text — a signal that the question is about a
    # public timetable/curriculum document, not the user's own ERP record.
    # Referenced by the abstention gate in get_context().
    _EXPLICIT_PROGRAMME_IN_QUERY_RE = re.compile(
        r"\b(?:"
        r"b\.?tech|m\.?tech|m\.?sc|bs[\s\-]ms|b\.?des|m\.?des|ph\.?d|"
        r"ict(?:[\s\-]cs)?|mnc|evd|ece[\s\-]ai|cs[\s\-]ai|data\s+science|"
        r"first[\s-]year|second[\s-]year|third[\s-]year|fourth[\s-]year|"
        r"1st[\s-]year|2nd[\s-]year|3rd[\s-]year|4th[\s-]year|"
        r"semester\s+[1-8]|sem(?:ester)?\s+[1-8]|\bsem\s*[1-8]\b|"
        r"postgraduate|undergraduate|all\s+(?:students?|branches?|programs?)"
        r")\b",
        re.IGNORECASE,
    )

    @staticmethod
    def _has_explicit_programme_context(plan: dict) -> bool:
        """True when the query already has enough non-personal context that
        the academic-scope gate isn't needed — no personal scope required."""
        entities = plan.get("entities") or {}
        if (
            entities.get("program_name")
            or entities.get("course_code")
            or entities.get("course_name")
        ):
            return True
        # Fix #4 (RAG_Final_Benchmark_Report): "Can you explain 'NIRF
        # Classification of Five-Year Dual Degree Students'?" and similar
        # self-contained "explain/define this named policy or
        # classification" questions were falling through to the
        # ACADEMIC_SCOPE_UNAVAILABLE_RESPONSE bail-out ("I don't have your
        # academic programme details on file yet...") purely because
        # category=="academics", even though the question asks to explain
        # a rule in general, not "how does this apply to me" — it doesn't
        # need the asker's own year/semester/branch at all. intent=="general"
        # is the planner's own established signal for exactly this: a
        # non-personalized, definitional/comparison query (see the library
        # borrowing-limit examples above), so it's a reliable bypass here
        # too, without loosening the gate for genuinely personal curriculum
        # questions like "what electives can I take this semester".
        if plan.get("intent") == "general":
            return True
        return False

    @staticmethod
    def _eligible_results(results: list[dict], academic_scope) -> list[dict]:
        if academic_scope is None:
            return results
        return [
            result for result in results
            if academic_scope.document_is_eligible(result.get("metadata", {}))
        ]

    def _scope_program_names(self, academic_scope):
        """Program entity value(s) implied by a student's own academic scope.

        For a student on a branch that has its own corpus material (today only
        ICT-CS), this returns BOTH the branch's canonical name and the parent
        programme's, branch-specific first. That ordering matters and the list
        matters:

        - As a metadata filter, a multi-value list becomes ``$in``, so it
          widens the candidate set instead of pinning it to one program_name.
          Returning the branch name alone would exclude the generic
          B.Tech. (ICT) material that still applies to an ICT-CS student.
        - In `_retrieve_dual_path`, each value gets its own entity retrieval
          whose results are fused by RRF, so ICT-CS-specific documents get an
          independent shot at the pool rather than competing inside a single
          B.Tech. (ICT) query they would usually lose.
        """
        programme_id = getattr(academic_scope, "programme_id", None)
        if not programme_id:
            return []
        parent = self._canonical_program_name(programme_id)
        branch_name = BRANCH_PROGRAM_NAMES.get(getattr(academic_scope, "branch_id", None))
        names = [name for name in (branch_name, parent) if name]
        # Preserve order while dropping duplicates.
        return list(dict.fromkeys(names))

    def _normalize_program_name(self, name):
        if not name:
            return ""
            
        name = name.lower()

        name = re.sub(
            r"[^a-z0-9 ]",
            " ",
            name
        )

        name = re.sub(
            r"\s+",
            " ",
            name
        ).strip()

        name = name.replace(
            "b tech",
            "btech"
        )

        name = name.replace(
            "m tech",
            "mtech"
        )

        name = name.replace(
            "m des",
            "mdes"
        )

        name = name.replace(
            "m sc",
            "msc"
        )

        name = re.sub(
            r"\bph\s*d\b",
            "phd",
            name
        )

        return name
    
    def _canonical_program_name(self, name):

        if not name:
            return None

        key = self._normalize_program_name(name)

        canonical = self.PROGRAM_ALIASES.get(key)

        if canonical is None:
            from rapidfuzz import fuzz, process
            aliases_keys = list(self.PROGRAM_ALIASES.keys())
            matches = process.extract(key, aliases_keys, scorer=fuzz.ratio, limit=5)
            if matches:
                best_match = matches[0]
                s1 = best_match[1]
                if s1 >= 80.0:
                    canonical1 = self.PROGRAM_ALIASES[best_match[0]]
                    conflict = False
                    for other_match in matches[1:]:
                        s_other = other_match[1]
                        canonical_other = self.PROGRAM_ALIASES[other_match[0]]
                        if canonical_other != canonical1:
                            if s1 == s_other or (s1 - s_other) < 8.0:
                                conflict = True
                                break
                    if not conflict:
                        canonical = canonical1
                        logger.info(
                            "Fuzzy matched program name '%s' (normalized '%s') to alias '%s' (canonical '%s') with score %.2f",
                            name,
                            key,
                            best_match[0],
                            canonical,
                            s1
                        )

        if canonical is None:
            logger.warning(
                "Unknown program alias '%s' (normalized: '%s'); skipping program metadata filter.",
                name,
                key
            )
            return None

        return canonical

    @staticmethod
    def _smart_score(query: str, candidate: str) -> float:
        from rapidfuzz import fuzz
        
        q_parts = query.lower().split()
        c_parts = candidate.lower().split()
        
        if len(q_parts) == 0 or len(c_parts) == 0:
            return 0.0
            
        full_score = fuzz.WRatio(query, candidate)
        token_score = fuzz.token_sort_ratio(query, candidate)
        
        if len(q_parts) == 1:
            q_token = q_parts[0]
            c_first = c_parts[0]
            c_last = c_parts[-1] if len(c_parts) > 1 else ""
            first_score = fuzz.ratio(q_token, c_first)
            last_score = fuzz.ratio(q_token, c_last) if c_last else 0.0
            name_part_score = max(first_score, last_score)
            return (name_part_score * 0.70) + (full_score * 0.25) + (token_score * 0.05)
            
        q_first = q_parts[0]
        q_last = q_parts[-1]
        
        if len(c_parts) == 1:
            c_first = c_parts[0]
            c_last = c_parts[0]
        else:
            c_first = c_parts[0]
            c_last = c_parts[-1]
            
        first_score = fuzz.ratio(q_first, c_first)
        last_score = fuzz.ratio(q_last, c_last)
        
        return (first_score * 0.40) + (last_score * 0.40) + (full_score * 0.15) + (token_score * 0.05)

    def _resolve_person_name(self, name):
        result = {
            "original": name,
            "matches": [],
            "confidence": 0.0
        }
        
        if not name or not hasattr(self, "faculty_names") or not self.faculty_names:
            return result
        
        # Strip common titles before fuzzy matching
        cleaned = re.sub(r"^(prof\b\.?|professor\b|dr\b\.?|mr\b\.?|ms\b\.?|mrs\b\.?)\s*", "", name, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"\s*(sir|madam|ma'am|dr|prof)$", "", cleaned, flags=re.IGNORECASE).strip()

        # Check initials mapping (e.g. "PM", "AJ", "AMM", "PD", "AT", "PM sir")
        cleaned_initials = re.sub(r"[.\s]+", "", cleaned.upper())
        if hasattr(self, "faculty_initials_map") and cleaned_initials in self.faculty_initials_map:
            resolved_name = self.faculty_initials_map[cleaned_initials]
            logger.info("Resolved faculty initials '%s' -> '%s'", cleaned_initials, resolved_name)
            return {
                "original": name,
                "matches": [{"name": resolved_name, "score": 100.0}],
                "confidence": 100.0,
            }
        
        # Avoid matching short, generic terms unless recognized as initials above
        if len(cleaned) < 3:
            return result
            
        from rapidfuzz import fuzz, process
        # Get top 5 matches broadly
        matches = process.extract(cleaned.lower(), self.faculty_names_lower, scorer=fuzz.WRatio, limit=5)
        if not matches:
            return result
            
        # Filter out candidates where surname might match but first name diverges strongly
        filtered_matches = []
        for m in matches:
            cand_lower = m[0]
            cand_score = m[1]
            if cand_score >= 80.0 and not self._first_name_agrees(cleaned.lower(), cand_lower):
                logger.info(
                    "Rejected fuzzy faculty match '%s' (cleaned: '%s') -> '%s' "
                    "(Score: %.2f): first name does not match closely enough",
                    name, cleaned, self.faculty_names_map.get(cand_lower, cand_lower), cand_score,
                )
                continue
            filtered_matches.append(m)

        if not filtered_matches:
            return result

        scored_candidates = []
        for m in filtered_matches:
            m_name = m[0]
            corrected = self.faculty_names_map[m_name]
            score = self._smart_score(cleaned, m_name)
            scored_candidates.append({"name": corrected, "score": score})

        # Sort by smart score descending
        scored_candidates.sort(key=lambda x: x["score"], reverse=True)
        if not scored_candidates:
            return result

        highest_score = scored_candidates[0]["score"]

        if highest_score >= 90.0:
            result["matches"] = scored_candidates[:1]
            corrected = scored_candidates[0]["name"]
            logger.info("Fuzzy matched faculty name '%s' (cleaned: '%s') to '%s' (Score: %.2f)", name, cleaned, corrected, highest_score)
        elif highest_score >= 60.0:
            result["matches"] = scored_candidates[:3]
        else:
            result["matches"] = []

        result["confidence"] = highest_score

        return result

    @staticmethod
    def _first_name_agrees(query_lower: str, candidate_lower: str, threshold: float = 60.0) -> bool:
        """Guard against surname-only fuzzy matches swapping in the wrong person.

        `fuzz.WRatio` rewards overlapping substrings, so a query like "hari
        sharma" can score ~85 against "madhu kant sharma" purely because of
        the shared "sharma" — even though the actual person is completely
        different. Require the first name (first token) to also be a
        reasonably close match before trusting the correction, unless the
        whole query is already near-identical to the candidate (a plain
        typo, e.g. "hari shrma" -> "hari sharma") or the query is a bare
        single-token surname with nothing to compare.
        """
        from rapidfuzz import fuzz

        if fuzz.ratio(query_lower, candidate_lower) >= 92.0:
            return True

        q_tokens = query_lower.split()
        c_tokens = candidate_lower.split()
        if len(q_tokens) < 2 or not c_tokens:
            return True

        return fuzz.ratio(q_tokens[0], c_tokens[0]) >= threshold

    @staticmethod
    def _should_speculate(query: str) -> bool:
        """Cheap pre-planner guess at whether use_speculative could be true.

        Only short queries without multi-entity/comparison markers stand a
        realistic chance of producing an entity-free, non-decomposed plan
        (the conditions use_speculative checks). False negatives are safe:
        get_context falls back to running the dual path synchronously.
        """
        words = (query or "").split()
        if not words or len(words) > SPECULATIVE_MAX_QUERY_WORDS:
            return False
        return not SPECULATION_BLOCKERS_RE.search(query)

    @staticmethod
    def _trim_stage1_pool(results, cap=None):
        """Cap the stage-1 rerank pool to the strongest retrieval candidates.

        Entity-matched chunks (entity_match=True) are kept unconditionally:
        they enter the pool with score 0.0 by design (the cross-encoder
        assigns their real score), so any score-sorted cap would evict
        exactly the chunks the entity path exists to protect. The remaining
        slots go to the best of the rest by best-available retrieval score
        (multi_query_score once query variants are fused, because per-variant
        scores are normalized separately and are not comparable; fusion_score
        for dual-path chunks, reranked_score for decomposed sub-query
        survivors, then raw score/cosine_score).
        """
        if cap is None:
            cap = STAGE1_RERANK_POOL_CAP
        if len(results) <= cap:
            return results

        def best_score(item):
            for key in ("multi_query_score", "fusion_score", "reranked_score", "entity_score", "score", "cosine_score"):
                value = item.get(key)
                if value is not None:
                    return float(value)
            return 0.0

        entity_matched = [r for r in results if r.get("entity_match")]
        others = [r for r in results if not r.get("entity_match")]
        remaining_slots = max(cap - len(entity_matched), 0)
        others = sorted(others, key=best_score, reverse=True)[:remaining_slots]
        return entity_matched + others

    def get_context(
        self,
        query,
        history=None,
        user_role: str = "public",
        academic_scope=None,
        identity=None,
        title_hint: str = None,
        standalone: bool = False,
    ):
        """Retrieve evidence for ONE question.

        ``standalone=True`` means the caller already resolved the question
        against the conversation (see QueryUnderstanding), so the legacy
        pronoun-gated rewrite is skipped.
        """
        search = self._search_context(
            query, history, user_role, academic_scope, identity, title_hint, standalone,
        )
        if search.get("final") is not None:
            return search["final"]
        return self._assemble_context(search["search"], academic_scope=academic_scope)

    def _search_context(
        self,
        query,
        history=None,
        user_role: str = "public",
        academic_scope=None,
        identity=None,
        title_hint: str = None,
        standalone: bool = False,
    ):
        """Plan, retrieve and rerank for one question.

        Returns ``{"final": <abstention result>}`` when retrieval cannot
        proceed, otherwise ``{"search": {...}}`` holding the relevant, ranked
        chunks for _select_final_chunks / _assemble_context.
        """
        allowed_roles = get_allowed_roles(user_role)
        public_programme_search = "public" in allowed_roles
        original_query = query

        query_lower = query.lower()

        # Fix #6 (original): narrow the rewrite trigger to avoid spurious LLM
        # calls for short but self-contained questions (e.g. "What is the
        # fee?"). Rewrite only when:
        #   (a) a pronoun / reference phrase is present in the query, OR
        #   (b) the query is <=3 words AND the first word is a pronoun
        #       (genuine fragment follow-up like "And him?" or "What about it?")
        #
        # Fix #11 (context-loss regression): (a)/(b) alone missed the far more
        # common case of a topic-continuation follow-up that carries no
        # pronoun at all — "All programs combined in BSMS" right after "what
        # is total no. of seats in BSMS?" — which retrieval then answered as
        # a brand-new, unrelated question instead of resolving it against the
        # prior turn. Pronoun-spotting can't generalize to that pattern, so
        # (c) also rewrites any short-ish query once real history exists:
        # short follow-ups are exactly where implicit context is common,
        # whether or not they use a pronoun. Longer queries still skip the
        # LLM call since they're overwhelmingly self-contained on their own.
        PRONOUN_REFS = [
            "he", "his", "him", "she", "her", "they", "their", "them",
            "it", "its", "that faculty", "that professor", "that event",
            "that program", "this program", "this event",
            "the same one", "the same"
        ]
        SHORT_PRONOUN_STARTERS = {
            "he", "his", "him", "she", "her", "they", "their", "them",
            "it", "its", "what about", "how about"
        }
        SHORT_FOLLOWUP_WORD_LIMIT = 8
        has_pronoun = any(
            re.search(rf"\b{re.escape(ref)}\b", query_lower)
            for ref in PRONOUN_REFS
        )
        is_short_fragment = (
            len(query.split()) <= 3
            and any(query_lower.startswith(p) for p in SHORT_PRONOUN_STARTERS)
        )
        is_short_followup = len(query.split()) <= SHORT_FOLLOWUP_WORD_LIMIT
        needs_rewrite = (
            bool(history)
            and not standalone
            and (has_pronoun or is_short_fragment or is_short_followup)
        )

        if needs_rewrite:
            query = self.rewriter.rewrite(
                query,
                history,
                academic_scope=academic_scope,
            )
        # The clean, self-contained question the answer model sees. Everything
        # appended below (aliases, section names, expanded terms) is for
        # retrieval only.
        standalone_query = query

        course = self._course_search(standalone_query, allowed_roles, academic_scope)
        if course:
            return {"search": {**course, "original_query": original_query}}

        query = get_institution_resolver().resolve(query)

        logger.info(
            "retrieval query lengths original=%d standalone=%d search=%d",
            len(original_query or ""), len(standalone_query or ""), len(query or ""),
        )

        future_plan = self.executor.submit(self.planner.plan, query, academic_scope, identity)

        # Scope-derived programme names are soft retrieval signals. Keeping them
        # separate from planner entities lets the entity path use them without
        # turning them into a semantic metadata filter or disabling speculation.
        scope_entities = {}
        if academic_scope and getattr(academic_scope, "programme_id", None):
            inferred_progs = self._scope_program_names(academic_scope)
            if inferred_progs:
                scope_entities["program_name"] = (
                    inferred_progs[0] if len(inferred_progs) == 1 else inferred_progs
                )

        # Submit the speculative retrieval call to executor. It runs the
        # semester-expanded query without query entities, while retaining the
        # student's programme only as a soft entity-path signal.
        # Gated by _should_speculate: queries whose plans will almost surely
        # discard the speculative result (entities/decomposition/etc.) no
        # longer pay for it or contend for node4 inference slots. If skipped
        # but the plan turns out simple, the use_speculative branch below
        # runs the same dual path synchronously.
        query_speculative = self._expand_semesters(query)
        future_speculative = None
        if self._should_speculate(query):
            future_speculative = self.executor.submit(
                self._retrieve_dual_path,
                query_speculative,
                {"scope_entities": scope_entities},
                allowed_roles,
                academic_scope,
            )

        try:
            plan = future_plan.result()
        except Exception as exc:
            # A planner outage must degrade retrieval quality, not fail the
            # whole request.
            logger.error("query planner failed; using fallback plan: %s", exc)
            from pipeline.query_diagnostics import record_degraded
            record_degraded('retrieval.planner_fallback')
            plan = self.planner.fallback_plan()

        entities = plan.setdefault("entities", {})
        raw_years = entities.pop("rule_year", None)
        year_values = raw_years if isinstance(raw_years, list) else [raw_years]
        rule_years = []
        for value in year_values:
            if type(value) not in (str, int):
                continue
            label = str(value).strip()
            if label and label not in rule_years:
                rule_years.append(label)
        if rule_years:
            entities["rule_year"] = rule_years

        plan["temporal_intent"] = bool(
            RECENCY_INTENT_RE.search(standalone_query)
            or plan.get("retrieval_intent") in ("policy_version", "event_version")
            or rule_years
        )

        if scope_entities and not entities.get("program_name"):
            plan["scope_entities"] = scope_entities

        # Check if the plan contains anything that modifies retrieval or query
        has_entities = any(entities.get(k) for k in [
            "faculty_name", "person_name", "event_name", "program_name", "department_name", 
            "scholarship_name", "course_code", "course_name", "semester", "rule_year"
        ])
        decomposed_queries = plan.get("query_decomposition")
        if public_programme_search and isinstance(decomposed_queries, list) and len(decomposed_queries) == 1:
            # A one-item decomposition is a restatement, with no separate
            # questions to divide the evidence budget between.
            decomposed_queries = None
        is_claim_verification = plan.get("is_claim_verification", False)
        # Fix RP-PROGLIST: requires_complete_list was left entirely to the
        # planner LLM's per-turn judgment, which flagged broad "what
        # programs does DAU offer?"-style queries inconsistently — on the
        # turns it missed, the final top_k stayed at the default cap (5),
        # the cross-encoder reranker then favoured longer, keyword-dense
        # dual-degree (BS-MS) chunks over the plainer B.Tech ICT bullet, and
        # BS-MS silently displaced B.Tech ICT out of the answer. Since
        # _scatter_gather_filter already deterministically (and generically,
        # for any current or future program_list-tagged doc) detects this
        # query shape for the metadata filter, reuse that same signal here
        # so the complete-list top_k boost fires every time, not just when
        # the planner also happens to notice.
        requires_complete_list = plan.get("requires_complete_list", False) or bool(
            self._scatter_gather_filter(plan, query)
        )
        plan_required_sections = plan.get("retrieval_hints", {}).get("required_sections", [])
        expanded_terms = plan.get("expanded_terms", [])

        use_speculative = (
            not has_entities
            and not decomposed_queries
            and not is_claim_verification
            and not requires_complete_list
            and not plan_required_sections
            and not expanded_terms
        )

        retrieval_intent = plan.get("retrieval_intent", "general")

        # Abstain only for personal/"my programme" curriculum questions when we
        # cannot resolve the student's AcademicScope. If the user (or rewriter)
        # already named a programme/course, retrieve without personal scope —
        # curriculum docs are public and the named entity is enough to filter.
        # Fix EP-OVERRIDE (rag_detailed_report Aug 2026): also bypass when the
        # raw query explicitly names a programme abbreviation, year ordinal, or
        # semester number — these are always public timetable/curriculum queries.
        _explicit_prog_in_query = bool(
            RetrievalPipeline._EXPLICIT_PROGRAMME_IN_QUERY_RE.search(original_query or "")
        )
        if (
            user_role == "student"
            and self._requires_academic_scope(plan)
            and academic_scope is None
            and not self._has_explicit_programme_context(plan)
            and not _explicit_prog_in_query
        ):
            return {"final": {
                "query": original_query,
                "corrected_query": query,
                "standalone_query": standalone_query,
                "plan": plan,
                "chunks": [],
                "context": "<context>\n</context>",
                "sources": [],
                "top_k_before_rerank": 0,
                "top_k_after_rerank": 0,
                "abstention_reason": "academic_scope_unavailable",
            }}

        if use_speculative:
            if future_speculative is not None:
                logger.info("Speculative retrieval query matched; reusing speculative results.")
                results = future_speculative.result()
            else:
                logger.info("Speculation was skipped by heuristic but plan is simple; running dual path synchronously.")
                results = self._retrieve_dual_path(
                    query_speculative,
                    {"scope_entities": scope_entities},
                    allowed_roles,
                    academic_scope,
                )
            corrected_query = query
        else:
            # Fix RP-MYTH: replaces the old static MYTH_BUST_PATTERNS keyword list
            # that lived in aura_chat.py. The query_planner LLM already classifies
            # every query's intent and entities — it is the single correct place
            # to also flag claim-verification framing ("is this true", "I was told
            # that...", etc.), since that classification generalizes to any phrasing
            # in any language/dialect mix the planner sees, unlike a static list of
            # English phrases. If the plan signals claim verification, append a
            # retrieval-side directive so the matched chunk's policy/rule language
            # ranks higher — this also lets the answer generator give a direct
            # verdict instead of exploring multiple interpretations (Type9 latency).
            if is_claim_verification:
                query = query + " policy rule regulation verify"

            # Fix RP-FEE: replaces the old static FEE_KEYWORDS list. The retrieval
            # intent "admissions_information" combined with required_sections
            # already containing "Fee"/"Fees Structure"/"Tuition" (set generically
            # by the planner's few-shot examples, not by string-matching here) is
            # sufficient signal — no separate keyword list needed. We simply
            # surface the planner's own required_sections into the BM25 query
            # so its classification has retrieval-side effect.
            if plan_required_sections:
                # Append a small number of the most specific (longest) section
                # names so BM25 keyword matching benefits from exactly what the
                # planner identified as relevant — generalizes to ANY section
                # heading the planner names (Fee, Dean of Academic Programs,
                # Board of Studies, etc.) without a static list of any kind.
                top_sections = sorted(plan_required_sections, key=len, reverse=True)[:3]
                query = query + " " + " ".join(top_sections)

            # Fix RP-VOCAB: replaces the old static LAUNDRY_KEYWORDS / MOVEIN_KEYWORDS
            # lists. The planner's expanded_terms field (Fix QP7) does the same
            # informal-to-formal vocabulary translation generically, per-query,
            # using the LLM's own knowledge of DAU document phrasing — instead of
            # a fixed Python list that only covers terms already seen in testing.
            # This is the single mechanism that handles ANY future vocabulary gap
            # (dhobi, mattress, role-name confusion, or anything not yet tested)
            # without requiring a code change.
            if expanded_terms:
                query = query + " " + " ".join(expanded_terms[:5])

            # Fix RP-COMPLETE: negation ("What is NOT X") and enumeration
            # ("how many total X") questions need the FULL set of relevant
            # chunks, not just the top-5 semantically closest ones — otherwise
            # the LLM only sees a partial list and cannot correctly identify
            # what is missing or excluded. Widen top_k generically using the
            # planner's requires_complete_list signal rather than hardcoding
            # per-entity-type retrieval counts.
            if requires_complete_list:
                plan["top_k"] = max(plan.get("top_k", 5), 12)

            # Correct entities inside the plan (e.g. fuzzy match faculty and program names)
            entities = plan.get("entities", {})
            
            # 1. Correct person_name
            person_val = entities.get("person_name")
            if person_val:
                names_to_process = person_val if isinstance(person_val, list) else [person_val]
                
                final_person_names = []
                final_faculty_names = []
                
                for name in names_to_process:
                    resolution = self._resolve_person_name(name)
                    confidence = resolution.get("confidence", 0.0)
                    matches = resolution.get("matches", [])
                    
                    if confidence >= 90.0 and matches:
                        # High confidence -> Definite Faculty
                        corrected_name = matches[0]["name"]
                        final_faculty_names.append(corrected_name)
                        
                        if corrected_name != name:
                            title_match = re.match(r"^(prof\b\.?|professor\b|dr\b\.?|mr\b\.?|ms\b\.?|mrs\b\.?)\s*", name, flags=re.IGNORECASE)
                            title_part = title_match.group(0) if title_match else ""
                            replacement = title_part + corrected_name
                            query = re.sub(re.escape(name), replacement, query, flags=re.IGNORECASE)
                            if plan.get("query_decomposition"):
                                plan["query_decomposition"] = [
                                    re.sub(re.escape(name), replacement, dq, flags=re.IGNORECASE)
                                    for dq in plan["query_decomposition"]
                                ]
                    elif matches:
                        # Ambiguous or Generic -> Multiple possible answers
                        final_person_names.append(name)
                        candidate_names = " ".join([m["name"] for m in matches])
                        query = query + " " + candidate_names
                        if plan.get("query_decomposition"):
                            plan["query_decomposition"] = [
                                dq + " " + candidate_names
                                for dq in plan["query_decomposition"]
                            ]
                    else:
                        # Generic person -> No matches at all (empty DB)
                        final_person_names.append(name)
                
                if final_person_names:
                    entities["person_name"] = final_person_names if len(final_person_names) > 1 else final_person_names[0]
                else:
                    entities.pop("person_name", None)
                    
                if final_faculty_names:
                    entities["faculty_name"] = final_faculty_names if len(final_faculty_names) > 1 else final_faculty_names[0]

            # 2. Correct program_name
            program_val = entities.get("program_name")
            if program_val:
                if isinstance(program_val, list):
                    corrected_list = []
                    for prog in program_val:
                        canonical_prog = self._canonical_program_name(prog)
                        if canonical_prog:
                            corrected_list.append(canonical_prog)
                        else:
                            corrected_list.append(prog)
                    entities["program_name"] = corrected_list
                elif isinstance(program_val, str):
                    canonical_prog = self._canonical_program_name(program_val)
                    if canonical_prog:
                        entities["program_name"] = canonical_prog

            corrected_query = query

            query = self._expand_semesters(query)

            entities = plan.get("entities", {})

            event_name = entities.get("event_name")

            program_name = entities.get("program_name")

            # Fix E: only augment the query string with entity names when the
            # planner is confident about the extraction (entity_confidence >= 0.80).
            # A low-confidence wrong extraction (e.g. program_name on a general
            # internship question) biases the embedding toward wrong chunks.
            entity_confidence = plan.get("entity_confidence", 0.5)

            if entity_confidence >= 0.80:
                if isinstance(event_name, str):
                    query += " " + event_name
                elif isinstance(event_name, list):
                    query += " " + " ".join(str(e) for e in event_name)

                if isinstance(program_name, str):
                    query += " " + program_name
                elif isinstance(program_name, list):
                    query += " " + " ".join(program_name)

            # Retrieval filters are constructed inside _retrieve_dual_path (and,
            # for decomposed plans, per sub-query below) — not here. Building a
            # metadata_filter at this point would be dead code, and wiring it into
            # the dual path would wrongly entity-filter the semantic path, which is
            # deliberately entity-free. policy_version breadth (retrieving across
            # policy editions) comes from that entity-free semantic search plus the
            # reranker's policy_version section boosts, so no override is needed.

            # Fix TY1: temporal year anchor — if the planner extracted a rule_year
            # (e.g. "2024-25") from the query, inject it into the retrieval query
            # so BM25 keyword matching prioritises documents whose title or heading
            # contains that year string. This fixes Om report failures where
            # "under the 2024-25 PhD rules" retrieves the 2019-20 document instead.
            if rule_years:
                # Augment the query string so BM25 scores year-matching chunks higher
                query += " " + " ".join(rule_years)
                # Also boost it as a required section heading in the plan hints
                hints = plan.setdefault("retrieval_hints", {})
                existing_sections = hints.get("required_sections", [])
                hints["required_sections"] = existing_sections + [
                    year for year in rule_years if year not in existing_sections
                ]

            # Fix #10: compute alias_resolved / top_k boost BEFORE the decomposed
            # branch so the same widened top_k applies to non-decomposed queries
            # entering _retrieve_dual_path. Previously this lived only inside the
            # decomposed block, so bare sentinel aliases ("mtech") got top_k=5
            # on non-decomposed paths — too narrow for an unfiltered index search.
            base_top_k = plan.get("top_k", 5)
            raw_program = plan.get("entities", {}).get("program_name", "")
            # Guard: program_name may be a list for multi-program queries; take the
            # first element for the alias-resolved / top_k heuristic only.
            if isinstance(raw_program, list):
                raw_program_scalar = raw_program[0] if raw_program else ""
            else:
                raw_program_scalar = raw_program
            canonical_program = self._canonical_program_name(raw_program_scalar) if raw_program_scalar else None
            alias_resolved = (
                canonical_program is not None
                and canonical_program not in self.BROAD_PROGRAM_SENTINELS
            )
            effective_top_k = base_top_k if alias_resolved else max(base_top_k, 15)
            # Write it back so _retrieve_dual_path and sub-query loops both see it.
            plan["top_k"] = effective_top_k

            if decomposed_queries:
                all_results = []

                # Fix #10: top_k already computed above (applies to both paths)
                retrieval_top_k = effective_top_k

                for subquery in decomposed_queries:
                    subquery_expanded = self._expand_semesters(subquery)

                    # Issue 2 fix: hard-filter this sub-query's candidate pool
                    # to recent document_year when the original query (not
                    # just this sub-query fragment) signals recency intent.
                    sub_recency_filter = self._recency_filter(plan, query)
                    sub_scatter_filter = self._scatter_gather_filter(plan, query)

                    sub_metadata_filter = self._combine_filters(
                        self._build_metadata_filter(plan, subquery_expanded),
                        sub_recency_filter,
                        sub_scatter_filter,
                        self._academic_scope_filter(academic_scope),
                    )
                    if allowed_roles:
                        auth_filter = {"authorization": {"$in": allowed_roles}}
                        sub_metadata_filter = self._combine_filters(sub_metadata_filter, auth_filter)

                    sub_results = (
                        self.retriever.retrieve(
                            query=subquery_expanded,
                            top_k=retrieval_top_k,
                            metadata_filter=sub_metadata_filter,
                            allowed_roles=allowed_roles
                        )
                    )

                    # Query entity filters may be relaxed only within the same
                    # role and academic scope. Applicability never broadens.
                    if not sub_results and sub_metadata_filter:
                        fallback_filter = self._combine_filters(
                            {"authorization": {"$in": allowed_roles}} if allowed_roles else None,
                            self._academic_scope_filter(academic_scope),
                        )
                        sub_results = (
                            self.retriever.retrieve(
                                query=subquery_expanded,
                                top_k=retrieval_top_k,
                                metadata_filter=fallback_filter,
                                allowed_roles=allowed_roles
                            )
                        )

                    # Fix CP1: for cross-policy comparison queries, even if the
                    # filtered retrieval returns some results, those may all be
                    # from ONE policy. If this sub-query is retrieving the second
                    # leg and results overlap heavily with already-seen chunk IDs,
                    # also retry filter-free (preserving DLS) to maximise distinct coverage.
                    if sub_results and sub_metadata_filter:
                        already_seen_ids = {r["id"] for r in all_results}
                        new_in_sub = [r for r in sub_results if r["id"] not in already_seen_ids]
                        if len(new_in_sub) == 0:
                            # All sub-results already collected — retry without filter (preserving DLS)
                            fallback_filter = self._combine_filters(
                                {"authorization": {"$in": allowed_roles}} if allowed_roles else None,
                                self._academic_scope_filter(academic_scope),
                            )
                            extra = self.retriever.retrieve(
                                query=subquery_expanded,
                                top_k=retrieval_top_k,
                                metadata_filter=fallback_filter,
                                allowed_roles=allowed_roles
                            )
                            new_extra = [r for r in extra if r["id"] not in already_seen_ids]
                            if new_extra:
                                sub_results = new_extra

                    sub_reranked = (
                        self.reranker.rerank(
                            query=subquery_expanded,
                            results=sub_results,
                            plan=plan
                        )
                    )

                    # Fix SR1: raised per-sub-query cap from 3 → 4 for multi-entity
                    # (comparison) queries. With 3 chunks per sub-query and 2 sub-
                    # queries, the joint rerank pool was only 6 items — often not
                    # enough distinct coverage when one leg returns weak results.
                    # 4 per sub-query gives an 8-item joint pool for 2-way comparisons.
                    sub_limit = 4 if plan.get("multi_entity_query") else 3
                    all_results.extend(
                        sub_reranked[:sub_limit]
                    )

                results = all_results
            
            else:
                # Main query retrieval using dual path (returns 50-60 chunks)
                results = self._retrieve_dual_path(
                    query, plan, allowed_roles=allowed_roles, academic_scope=academic_scope,
                    public_programme_search=public_programme_search,
                )

        from pipeline.retrieval.multi_query import generate_queries, merge_ranked
        variants = generate_queries(standalone_query)
        if len(variants) > 1:
            pools = [results]
            for variant in variants[1:]:
                try:
                    pools.append(self._retrieve_dual_path(
                        variant, plan, allowed_roles=allowed_roles, academic_scope=academic_scope
                    ))
                except Exception as exc:
                    logger.warning("Query variant retrieval failed (%s)", type(exc).__name__)
                    from pipeline.query_diagnostics import record_degraded
                    record_degraded('retrieval.variant_failed')
            results = merge_ranked(pools)

        # ── Entity-based retrieval (professor's algorithm) ─────────────────
        # Merge entity-matched chunks (Step 2: Chunks→Triples→Entity) with
        # the vector/BM25 results into a unified chunk pool for reranking.
        # Fix RP1: previously two separate blocks existed — one guarded by
        # `not decomposed_queries` and a second unconditional one. For
        # non-decomposed queries both ran, injecting entity chunks twice
        # (before dedup). Collapsed into a single unconditional block so
        # entity retrieval runs exactly once for all query types.
        if self.entity_retriever:
            # The student's own programme is a useful signal only for
            # programme questions; for fees, hostel or clubs it would crowd the
            # pool with that programme's curriculum chunks.
            soft_entities = (
                dict(plan.get("scope_entities") or {})
                if plan.get("retrieval_intent") in PROGRAMME_INTENTS
                else {}
            )
            soft_entities.update(entities)
            entity_chunks = self.entity_retriever.retrieve_by_entities(
                soft_entities,
                allowed_roles=allowed_roles,
                academic_scope=academic_scope,
            )
            if entity_chunks:
                logger.debug(
                    "Entity retriever added %d candidate chunks to pool.",
                    len(entity_chunks),
                )
                # Tagged so _trim_stage1_pool keeps them unconditionally —
                # they carry score 0.0 until the cross-encoder scores them.
                for chunk in entity_chunks:
                    chunk["entity_match"] = True
                results = results + entity_chunks

        from .service_hours import hours_hits
        schedules = []
        if not title_hint and len(decomposed_queries or []) <= 1:
            roles = ["public"] if user_role == "student" and academic_scope is None else allowed_roles
            schedules = hours_hits(getattr(getattr(self, "retriever", None), "bm25", None), standalone_query, roles, academic_scope)
        primary = None
        curriculum_primary = None
        if (
            "public" in allowed_roles
            and not title_hint
            and not requires_complete_list
            and len(decomposed_queries or []) <= 1
        ):
            primary = self._institutional_evidence(standalone_query, allowed_roles, academic_scope)
            if primary is None:
                curriculum_primary = self._curriculum_evidence(standalone_query, allowed_roles, academic_scope)
                primary = curriculum_primary or self._faculty_profile_evidence(
                    standalone_query, allowed_roles, academic_scope
                )
            if primary:
                # Preserve the verified section match through candidate capping.
                results = [{**primary, "entity_match": True}, *results]
        seen = set()
        deduped = []

        for result in results:
            chunk_id = result["id"]
            if chunk_id not in seen:
                deduped.append(result)
                seen.add(chunk_id)

        # Copies: the reranker annotates chunk dicts in place, and several
        # questions of one message rerank concurrently.
        results = [dict(r) for r in self._eligible_results(deduped, academic_scope)]
        pool_size = len(results)

        # Trim the pool before the cross-encoder pass — see
        # STAGE1_RERANK_POOL_CAP / _trim_stage1_pool.
        results = self._trim_stage1_pool(results)

        # If decomposed sub-queries were already reranked per leg, keep their
        # per-leg scores instead of re-reranking against a joined query (which
        # can evict one leg of a comparison via the relative cutoff).
        reranked = [r for r in results if decomposed_queries and r.get("reranked_score") is not None]
        pending = [r for r in results if not decomposed_queries or r.get("reranked_score") is None]
        if pending:
            reranked.extend(self.reranker.rerank(
                query=get_institution_resolver().resolve(standalone_query),
                fallback_query=standalone_query,
                results=pending,
                plan=plan,
            ))
        if decomposed_queries:
            reranked.sort(key=lambda c: c.get("reranked_score") or 0.0, reverse=True)
        relevant = self._drop_irrelevant(reranked, requires_complete_list=requires_complete_list)
        if schedules:
            # The same structured evidence survives a lexical-only or empty rerank.
            ids = {s["id"] for s in schedules}
            relevant = [{**s, "reranked_score": 1.0} for s in schedules] + [c for c in relevant if c["id"] not in ids]
        if not decomposed_queries and not subject_supported(standalone_query, relevant):
            relevant = []
        if primary:
            relevant.sort(key=lambda item: item["id"] != primary["id"])
        if (
            public_programme_search and curriculum_primary and relevant
            and relevant[0]["id"] == curriculum_primary["id"]
            and not plan.get("multi_entity_query")
        ):
            policy = curriculum_primary["metadata"]
            programme = policy.get("programme_id")
            if policy.get("category") == "policies" and programme:
                # An exact policy passage supplies the requested fact. Keep
                # generic and unclassified evidence, and exclude only chunks
                # whose applicability explicitly names a different programme.
                relevant = [
                    chunk for chunk in relevant
                    if chunk["metadata"].get("applicability_scope") not in {"curriculum", "programme"}
                    or chunk["metadata"].get("programme_id") in (None, "", programme)
                ]
        logger.info(
            "rerank pool=%d scored=%d relevant=%d top=%s",
            pool_size,
            len(reranked),
            len(relevant),
            [
                (c.get("metadata", {}).get("title"), round(c.get("reranked_score", 0.0), 3))
                for c in relevant[:5]
            ],
        )

        if not relevant:
            return {"final": {
                "query": original_query,
                "corrected_query": corrected_query,
                "standalone_query": standalone_query,
                "plan": plan,
                "chunks": [],
                "context": "<context>\n</context>",
                "sources": [],
                "citation_map": {},
                "top_k_before_rerank": pool_size,
                "top_k_after_rerank": 0,
                "abstention_reason": "no_relevant_documents",
            }}

        return {"search": {
            "original_query": original_query,
            "corrected_query": corrected_query,
            "standalone_query": standalone_query,
            "plan": plan,
            "relevant": relevant,
            "pool_size": pool_size,
            "requires_complete_list": requires_complete_list,
            "retrieval_intent": retrieval_intent,
            "title_hint": title_hint,
        }}

    def _course_search(self, standalone_query, allowed_roles, academic_scope):
        """Shared direct lookup for ordinary and folder-planned questions."""
        course_file = self._course_file_evidence(standalone_query, allowed_roles, academic_scope)
        course_evidence = course_file or self._course_credit_evidence(
            standalone_query, allowed_roles, academic_scope,
        )
        if course_evidence is not None:
            return {
                "original_query": standalone_query,
                "corrected_query": standalone_query,
                "standalone_query": standalone_query,
                "plan": {"top_k": 1},
                "relevant": [course_evidence],
                "pool_size": 1,
                "requires_complete_list": False,
                "retrieval_intent": "general",
                "title_hint": None,
                "course_file": course_file is not None,
            }

    def _course_overviews(
        self, question, allowed_roles, academic_scope, academic_year=None, limit=8, *, title=None, terms=None,
    ):
        from .course_codes import match_course_title, referenced_codes

        codes = referenced_codes(question)
        lexical = getattr(getattr(self, "retriever", None), "bm25", None)
        if lexical is None or len(codes) > 1 or (not codes and not title):
            return []
        course_filter = {
            "applicability_scope": "course",
            "h2": "Course Overview",
            "authorization": {"$in": allowed_roles},
        }
        if academic_year:
            course_filter["academic_year"] = academic_year
        if codes:
            course_filter["course_code"] = next(iter(codes))
        filters = self._combine_filters(course_filter, self._academic_scope_filter(academic_scope))
        if not codes:
            visible = self._eligible_results(lexical.course_overviews(filters), academic_scope)
            if terms:
                visible = [hit for hit in visible if offering_term(hit["metadata"]) in terms]
            return match_course_title(title, visible)
        hits = lexical.retrieve(question, top_k=limit, metadata_filter=filters, allowed_roles=allowed_roles)
        return self._eligible_results(hits, academic_scope)

    def _course_file_evidence(self, question, allowed_roles, academic_scope) -> dict | None:
        """Resolve a course document or teaching assignment from a visible overview."""
        from pipeline.ingestion.chunking.metadata_extractors import (
            academic_year_start, normalize_academic_year_label,
        )

        from .course_codes import asks_about_course_contents, referenced_codes

        # The patterns below read single spaces, so a long gap costs no extra time.
        question = tidy_question(question)
        if asks_about_course_contents(question):
            return None
        prefix = (r"(?:please\s+)?(?:(?:show|find|open|get|give)(?:\s+me)?\s+)?(?:the\s+)?"
                  r"(?:(?:latest|current)\s+)?")
        document = r"(?:course\s+(?:file|policy)|syllabus)"
        reference_pattern = r"([^?;!\n]+?)"
        end = r"\s?[?.!]?"
        request = re.fullmatch(prefix + document + r"\s+(?:of|for)\s+" + reference_pattern + end,
                               question, re.I) or re.fullmatch(
            prefix + reference_pattern + r"\s+" + document + end, question, re.I,
        )
        instructor = re.fullmatch(
            r"(?:who (?:teaches|is teaching|taught)|(?:who is |who's )?(?:the )?"
            r"(?:instructor|professor|faculty)(?: for| of)?)\s+" + reference_pattern + end,
            question, re.I,
        )
        if not request and not instructor:
            return None
        reference = (request or instructor)[1]
        if instructor and referenced_codes(reference) and not re.fullmatch(
            r"[a-z]{2,5}[ -]?\d{3,4}(?:\s+(?:(?:in |for )?sec(?:tion)?\.?[ -]?[a-z]|"
            r"(?:in )?(?:winter|autumn)(?:\s+20\d{2}[-–]\d{2,4})?))*", reference, re.I,
        ):
            return None
        if re.search(r"\b(?:and|or)\s+(?:also|what|how|who|when|show|list|give|tell)\b", reference, re.I):
            return None
        terms = set(re.findall(r"\b(autumn|winter)\b", reference.lower()))
        academic_year = normalize_academic_year_label(reference)
        if len(terms) > 1 or (re.search(r"\b20\d{2}\b", reference) and not academic_year):
            return None

        candidates = []
        for hit in self._course_overviews(
            question, allowed_roles, academic_scope, academic_year, limit=64, title=reference, terms=terms,
        ):
            metadata = hit["metadata"]
            if not (metadata.get("relative_path") or "").startswith("data/academics/course policies/"):
                continue
            season = offering_term(metadata)
            if terms and season not in terms:
                continue
            year = academic_year_start(metadata.get("academic_year")) or 0
            candidates.append(((year, season == "winter", metadata.get("is_latest") is True), hit))

        # Long overviews can be split. Prefer the assignment within the
        # selected offering, without falling back to older staff.
        overview = None
        if candidates:
            best, hit = max(candidates, key=lambda pair: (
                pair[0], bool(teaching_assignment(pair[1]["metadata"], question, require_slot=True)),
                bool(teaching_assignment(pair[1]["metadata"], question)),
            ))
            if request or teaching_assignment(hit["metadata"], question, require_slot=True):
                return hit
            # Keep a cited instructor without a slot as a fallback. A current slot
            # sheet still takes priority over an earlier offering's instructor.
            if teaching_assignment(hit["metadata"], question):
                overview = hit
        if not instructor or not referenced_codes(reference):
            return overview

        # Some electives have only a slot sheet this year. Search the visible
        # timetable rows by code and never cite a timetable as a course file.
        lexical = getattr(getattr(self, "retriever", None), "bm25", None)
        if lexical is None:
            return None
        filters = {"category": "Academics - Teaching Assignments", "authorization": {"$in": allowed_roles}}
        if academic_year:
            filters["academic_year"] = academic_year
        hits = lexical.retrieve(question, top_k=32, allowed_roles=allowed_roles, metadata_filter=(
            self._combine_filters(filters, self._academic_scope_filter(academic_scope))
        ))
        slots = []
        for entry in self._eligible_results(hits, academic_scope):
            meta = entry["metadata"]
            season = offering_term(meta)
            if (terms and season not in terms) or not slot_assignment(meta, question):
                continue
            rank = (academic_year_start(meta.get("academic_year")) or 0, season == "winter")
            if not candidates or rank >= best[:2]:
                slots.append((rank, entry))
        return max(slots, key=lambda pair: pair[0])[1] if slots else overview

    def _course_credit_evidence(self, question, allowed_roles, academic_scope) -> dict | None:
        """Resolve a credit lookup for one explicitly named course and offering."""
        from pipeline.ingestion.chunking.metadata_extractors import normalize_academic_year_label

        if not re.match(r"\s*(?:how many credits?\b|what (?:is|are) (?:the )?credits?\b)", question, re.I):
            return None
        if re.search(
            r"\b(?:and|or|vs|versus|compared?|before|needs?|needed|required|"
            r"prerequisites?|eligible|eligibility|earned|remaining|transfer)\b|[;?].+\w",
            question, re.I,
        ):
            return None

        terms = re.findall(r"\b(autumn|winter)(?:\s+semester)?\s+(20\d{2}[-–]\d{2})\b", question, re.I)
        if len(terms) != 1:
            return None
        term, year_label = terms[0]
        academic_year = normalize_academic_year_label(year_label)
        if not academic_year:
            return None

        credit_row = re.compile(r"^Field: \*\*Credits\*\*\. Details: (\d+(?:-\d+)*)\b", re.M)
        matches = []
        for hit in self._course_overviews(question, allowed_roles, academic_scope, academic_year):
            metadata = hit["metadata"]
            if term.lower() != offering_term(metadata):
                continue
            credit = credit_row.search(metadata["text"])
            if credit:
                matches.append((credit.group(1), hit))

        # Duplicate policies may agree. Leave conflicting credit records to normal retrieval.
        if len({credit for credit, _ in matches}) == 1:
            return matches[0][1]
        return None

    def _institutional_evidence(self, question, allowed_roles, academic_scope) -> dict | None:
        """Look up the institution's own section for an unambiguous owner and topic."""
        from .bm25_retriever import BM25Retriever
        from .topic_query import topic_query

        topic = topic_query(question)
        headings = {"vision": "Vision", "mission": "Mission", "quality policy": "Quality Policy"}
        # "Vision statement" names the same section as "vision".
        topic_key = re.sub(r"\s+statements?$", "", (topic or "").removeprefix("official "))
        heading = headings.get(topic_key)
        launch = re.search(r"\b(?:launch(?:ed)?|introduc(?:e|ed))\b", question, re.I)
        if launch and re.search(r"\b(?:program(?:me)?|minor)\b", question, re.I):
            heading = "Milestones"
        if not heading or "public" not in allowed_roles:
            return None
        lexical = getattr(self.retriever, "bm25", None)
        if lexical is None:
            return None
        filters = self._combine_filters(
            {"relative_path": "data/academics/about_us.md", "h2": heading,
             "authorization": {"$in": ["public"]}},
            self._academic_scope_filter(academic_scope),
        )
        hits = lexical.retrieve(question, top_k=8, metadata_filter=filters, allowed_roles=allowed_roles)
        if not hits and heading != "Milestones":
            # Exact public sections can be identified even when the heading's BM25 IDF is zero.
            hits = [
                {"id": chunk["chunk_id"], "metadata": chunk, "score": 1.0}
                for chunk in getattr(lexical, "chunks", ())
                if "public" in (chunk.get("authorization") or ())
                and lexical._matches_filter(chunk, filters)
            ]
        if heading == "Milestones":
            terms = set(re.findall(r"[a-z]+", topic or question.lower()))
            terms -= BM25Retriever.STOPWORDS | {
                "b", "tech", "btech", "program", "programme", "launched", "launch",
                "introduced", "introduce", "year", "date", "first", "honours", "honors",
            }
            if not terms:
                return None
            hits = [hit for hit in hits if any(
                re.search(r"\b(?:launched|introduced)\b", line, re.I)
                and terms.issubset(re.findall(r"[a-z]+", line.lower()))
                for line in hit["metadata"]["text"].splitlines()
            )]
        return next(iter(self._eligible_results(hits, academic_scope)), None)

    _ABOUT_SECTIONS = (("vision", "Vision"), ("mission", "Mission"), ("quality policy", "Quality Policy"))

    def _institutional_sections(self, question, allowed_roles, academic_scope) -> list[dict]:
        """The About Us sections that a question about the university itself names.

        One named section keeps the single lookup above. A question that names
        several, or names one beside other words ("is it DAU now, and what is
        its Vision?"), gets each section it names, in About Us order.
        """
        from .topic_query import university_level

        single = self._institutional_evidence(question, allowed_roles, academic_scope)
        if single:
            return [single]
        if "public" not in allowed_roles or not university_level(question):
            return []
        lexical = getattr(self.retriever, "bm25", None)
        if lexical is None:
            return []
        sections = []
        for word, heading in self._ABOUT_SECTIONS:
            if not re.search(rf"\b{word}\b", question, re.I):
                continue
            filters = self._combine_filters(
                {"relative_path": "data/academics/about_us.md", "h2": heading,
                 "authorization": {"$in": ["public"]}},
                self._academic_scope_filter(academic_scope),
            )
            hits = [
                {"id": chunk["chunk_id"], "metadata": chunk, "score": 1.0}
                for chunk in getattr(lexical, "chunks", ())
                if "public" in (chunk.get("authorization") or ())
                and lexical._matches_filter(chunk, filters)
            ]
            section = next(iter(self._eligible_results(hits, academic_scope)), None)
            if section:
                sections.append(section)
        return sections

    def _curriculum_evidence(self, question, allowed_roles, academic_scope) -> dict | None:
        """Promote public allocations and objectives identified by content and headings."""
        from .programme_match import programmes_in
        from .reranker import semester_numbers

        lexical = getattr(getattr(self, "retriever", None), "bm25", None)
        if lexical is None or "public" not in allowed_roles:
            return None
        query = question.casefold()
        programmes = programmes_in(question)
        if len(programmes) > 1 or re.search(r"\b(?:minor|honours?|latest|current|compare|20\d\d)\b", query):
            return None
        allocation = re.search(r"\b(foundation|elective|core|compulsory|mandatory)\b", query)
        credits = re.search(r"\bcredits?\b", query)
        objective = re.search(r"\b(?:about|covers?|covered|describe|contents?|objectives?|topics?|learn|what is)\b", query)
        if credits:
            if not allocation or not programmes:
                return None
        elif not objective:
            return None
        filters = self._combine_filters(
            {"authorization": {"$in": ["public"]}}, self._academic_scope_filter(academic_scope))
        hits = lexical.retrieve(question, top_k=20, metadata_filter=filters, allowed_roles=allowed_roles)
        hits = [hit for hit in self._eligible_results(hits, academic_scope)
                if "public" in hit["metadata"].get("authorization", ())
                and (not programmes or hit["metadata"].get("programme_id") in programmes)]
        if credits:
            categories = re.findall(r"\b(?:foundation|elective|core|compulsory|mandatory)\b", query)
            for hit in hits:
                meta = hit["metadata"]
                if meta.get("category") == "policies" and any(
                    re.search(rf"\b\d+\s+(?:credits?\s+(?:from\s+)?)?{term}\b.{{0,40}}credits?\b", meta["text"], re.I)
                    for term in categories
                ):
                    return hit
            return None

        semester = re.search(r"\bsem(?:ester)?\s*([ivx]+|\d+)\b", query)
        for hit in hits:
            meta = hit["metadata"]
            if not re.search(r"^Course Objectives?\s*:", meta["text"], re.M | re.I):
                continue
            heading = meta.get("h3") or meta.get("h2") or ""
            course = re.match(r"([A-Za-z]{2,5}\s*\d{3,4}[A-Za-z]?)\s+([^(]+)", heading)
            if not course:
                continue
            code, title = course.groups()
            if not (re.search(rf"\b{re.escape(code.replace(' ', '').lower())}\b", re.sub(r"(?<=[a-z]) +(?=\d)", "", query))
                    or title.strip().casefold() in query):
                continue
            if semester and not any(
                row["metadata"].get("relative_path") == meta.get("relative_path")
                and row["metadata"].get("course_code") == code
                and semester_numbers(row["metadata"].get("h3")) == semester_numbers(semester[1])
                for row in hits
            ):
                continue
            return hit
        return None

    def _faculty_profile_evidence(self, question, allowed_roles, academic_scope) -> dict | None:
        """Promote the requested field from one explicitly named public faculty profile."""
        query = " ".join(question.casefold().replace("’", "'").split())
        if re.search(r"\b(?:private|personal|home|projects?|grant|principal investigator|compare)\b", query):
            return None
        # A directory field is insufficient when the person is named as
        # a supervisor, office holder, alumnus or in a dated source.
        if re.search(r"\b(?:alumni|alumnus|alumna|warden|ragging|committee|annual report|"
                     r"joining date|joined|20\d{2}|19\d{2})\b", query):
            return None
        names = [
            name for name in getattr(self, "faculty_names", ())
            if name.casefold() in query and re.search(rf"(?<!\w){re.escape(name.casefold())}(?!\w)", query)
        ]
        identity_question = len(names) == 1 and bool(re.fullmatch(
            rf"(?:who is|who's|tell me about)\s+(?:dr\.?\s+)?{re.escape(names[0].casefold())}[?.!]?",
            query,
        ))
        facet_groups = (
            ("Contact Information", re.compile(r"\b(?:e-?mail|contact)\b"), re.compile(r"@(?:dau|daiict)\.ac\.in\b", re.I)),
            ("Education", re.compile(r"\b(?:ph\.?\s*d|doctorate)\b"), re.compile(r"\bph\.?\s*d\b", re.I)),
            ("Specialization", re.compile(r"\b(?:speciali[sz]ations?|research (?:areas?|interests?))\b"), None),
        )
        matched_facets = [g for g in facet_groups if g[1].search(query)]
        has_identity_clause = bool(re.search(r"\b(?:who is|who's|tell me about)\b", query))
        if identity_question:
            heading = "Biography"
            fact = None
        elif len(matched_facets) == 1 and not has_identity_clause:
            heading, facet_re, fact = matched_facets[0]
            if heading == "Education" and re.search(
                r"\b(?:publications?|supervis\w*|students?|thesis|dissertation|scholars?|guides?|"
                r"advis[oe]rs?|under|topics?|work(?:s|ed)? on|ph\.?\s*d on|labs?|laborator(?:y|ies))\b", query
            ):
                return None
            # "Who did a PhD under <professor>" is about the scholar.
            if re.search(r"\b(?:under|guided by|supervised by|scholars? of)\s+(?:(?:dr|prof|professor)\.?\s+)?"
                         + "(?:" + "|".join(re.escape(name.casefold()) for name in names) + ")", query):
                return None
            # "phd and room no" asks for two sections; this returns only one.
            if re.search(r"\band\b|&", query) and any(
                other.search(query) for label, other in _PROFILE_FIELDS if label != heading
            ):
                return None
            # Reject compound queries that ask for another clause alongside a single facet.
            if re.search(r"\b(?:and|also|as well as|plus)\b", query):
                if heading != "Specialization" or not re.search(r"\bresearch\s+(?:areas?|interests?)\s+and\s+(?:research\s+)?(?:areas?|interests?|speciali[sz]ations?)\b", query):
                    if re.search(r"\b(?:what|where|when|who|how|which|tell|give|show|is|are|did|does)\b", query.split(facet_re.search(query).group(0), 1)[-1]):
                        return None
        else:
            return None

        lexical = getattr(getattr(self, "retriever", None), "bm25", None)
        if len(names) != 1 or lexical is None or "public" not in allowed_roles:
            return None
        filters = self._combine_filters(
            {
                "document_type": "faculty",
                "faculty_name": {"$in": names},
                "h2": heading,
                "authorization": {"$in": ["public"]},
            },
            self._academic_scope_filter(academic_scope),
        )
        hits = lexical.retrieve(question, top_k=8, metadata_filter=filters, allowed_roles=allowed_roles)
        return next((
            hit for hit in self._eligible_results(hits, academic_scope)
            if "public" in hit["metadata"].get("authorization", ())
            and (fact is None or fact.search(hit["metadata"]["text"]))
        ), None)

    @staticmethod
    def _optimize_calendar_chunks(query: str, chunks: list) -> list:
        """Drop redundant/boilerplate calendar chunks to keep TPM low and relevance high."""
        if not chunks:
            return chunks
        q_lower = (query or "").lower()
        noise_sections = {"pdf source", "document metadata", "archived calendars", "contact us"}
        has_detailed_2026 = any(
            "academic_calendar_2026_27_detailed.md" in str(
                (c.get("metadata") or {}).get("relative_path")
                or (c.get("metadata") or {}).get("source_file")
                or ""
            ).lower()
            for c in chunks
        )
        asking_2025 = "2025" in q_lower
        terms = [t for t in ("autumn", "winter", "summer") if re.search(rf"\b{t}\b", q_lower)]
        target_term = terms[0] if len(terms) == 1 else None

        substantive = []
        for c in chunks:
            meta = c.get("metadata") or {}
            h2 = str(meta.get("h2") or "").strip().lower()
            path = str(meta.get("relative_path") or meta.get("source_file") or "").lower()
            if h2 in noise_sections:
                continue
            if has_detailed_2026 and not asking_2025 and path.endswith("academic_calendar.md"):
                continue
            if not h2 and "details all important dates" in str(meta.get("text") or "").lower():
                continue
            substantive.append(c)

        pool = substantive or chunks
        if target_term:
            term_matched = [
                c for c in pool
                if target_term in str((c.get("metadata") or {}).get("h2") or "").lower()
                or target_term in str((c.get("metadata") or {}).get("text") or "").lower()[:240]
            ]
            if term_matched:
                return term_matched
        return pool

    def _select_final_chunks(self, s, academic_scope=None, top_k_cap=None, expand_window=None):
        """Pick, order and neighbour-expand the chunks the answer model sees."""
        reranked = s["relevant"]
        plan = s["plan"]
        requires_complete_list = s["requires_complete_list"]
        retrieval_intent = s["retrieval_intent"]
        title_hint = s.get("title_hint")

        # Fix TK1/TK2: comparison and complete-list queries need more chunks
        # than the default; ContextBuilder widens its budget to match.
        if requires_complete_list:
            max_final = 15
        elif plan.get("multi_entity_query"):
            max_final = 8
        else:
            max_final = FINAL_TOP_K
        final_top_k = min(plan.get("top_k", FINAL_TOP_K), max_final)
        if top_k_cap:
            final_top_k = min(final_top_k, top_k_cap)

        is_calendar_query = bool(re.search(r"\bacademic\s+calendar\b", s["standalone_query"], re.I))
        if is_calendar_query:
            reranked = self._optimize_calendar_chunks(s["standalone_query"], reranked)
            if expand_window is None:
                expand_window = 0

        from pipeline.retrieval.langchain_retrievers import diversify, compress_candidates
        if not requires_complete_list:
            reranked = diversify(s["standalone_query"], reranked, getattr(self, "retriever", None), final_top_k)

        # Fix C (source_match_analysis Root Cause 4): an explicitly named
        # document ("According to 'Director General', ...") is lifted to the
        # front so a thematically similar document can't displace it.
        if title_hint:
            _hint_lower = title_hint.lower()
            _title_match = []
            _rest = []
            for chunk in reranked:
                doc_title = (
                    chunk.get("metadata", {}).get("title", "")
                    or chunk.get("metadata", {}).get("document_title", "")
                    or ""
                )
                if _hint_lower in doc_title.lower():
                    _title_match.append(chunk)
                else:
                    _rest.append(chunk)
            if _title_match:
                logger.debug(
                    "title_hint '%s' boosted %d chunk(s) to front of reranked list.",
                    title_hint,
                    len(_title_match),
                )
                reranked = _title_match + _rest

        from .context_evidence import select_context
        if not title_hint and not requires_complete_list:
            reranked = prefer_course_offerings(s["standalone_query"], reranked)
        if title_hint or requires_complete_list or plan.get("multi_entity_query"):
            final_chunks = reranked[:final_top_k]
        else:
            from .lambda_reranker import fuse_selected
            final_chunks = fuse_selected(select_context(s["standalone_query"], reranked, final_top_k))
        if expand_window is None:
            expand_window = 2 if retrieval_intent == "policy_version" else 1
        expanded = self._eligible_results(
            self._expand_adjacent_chunks(final_chunks, window=expand_window),
            academic_scope,
        )
        # Complete lists require every entry; extractive compression may omit rows.
        return expanded if requires_complete_list else compress_candidates(s["standalone_query"], expanded)

    def _assemble_context(self, s, academic_scope=None):
        course_file = s.get("course_file", False)
        final_chunks = self._select_final_chunks(s, academic_scope, expand_window=0 if course_file else None)
        built = self.builder.build(
            final_chunks,
            retrieval_intent=s["retrieval_intent"],
            requires_complete_list=s["requires_complete_list"],
        )
        context = {
            "query": s["original_query"],
            "corrected_query": s["corrected_query"],
            "standalone_query": s["standalone_query"],
            "plan": s["plan"],
            "chunks": final_chunks,
            "context": built["context"],
            "sources": built["sources"],
            "citation_map": built.get("citation_map", {}),
            "evidence_texts": built.get("evidence_texts", {}),
            "packed_chunks": [final_chunks[index] for index in built.get("included", ())],
            "top_k_before_rerank": s["pool_size"],
            "top_k_after_rerank": len(final_chunks),
        }
        if course_file:
            context["course_file"] = True
        return context

    # ── Several questions in one message ────────────────────────────────

    def _multi_executor(self):
        pool = getattr(self, "_multi_pool", None)
        if pool is None:
            from pipeline.llm_context import ContextThreadPoolExecutor as ThreadPoolExecutor
            pool = ThreadPoolExecutor(
                max_workers=max(1, int(os.getenv("AURA_MULTI_RETRIEVAL_WORKERS", "4"))),
                thread_name_prefix="aura-multi-rag",
            )
            self._multi_pool = pool
        return pool

    def _search_many(self, questions, history, user_role, academic_scope, identity, title_hints, standalone):
        def _one(q, hint):
            try:
                return self._search_context(
                    q, history, user_role, academic_scope, identity, hint, standalone
                )
            except Exception as exc:  # one failing question must not sink the rest
                logger.warning("multi-question retrieval failed (%s)", type(exc).__name__)
                from pipeline.query_diagnostics import record_degraded
                record_degraded('retrieval.subquery_failed')
                return {"error": exc}

        pool = self._multi_executor()
        futures = [pool.submit(_one, q, h) for q, h in zip(questions, title_hints)]
        results = [f.result() for f in futures]
        if results and all("error" in r for r in results):
            raise results[0]["error"]
        return results

    @staticmethod
    def _chunk_key(chunk):
        meta = chunk.get("metadata") or {}
        if chunk.get("id") is not None:
            return ("id", chunk["id"])
        if meta.get("document_id") is not None and meta.get("chunk_index") is not None:
            return ("coord", meta["document_id"], meta["chunk_index"])
        return ("obj", id(chunk))

    @classmethod
    def _merge_question_chunks(cls, selected):
        """Round-robin merge of per-question chunk lists.

        Rank-major order (every question's best chunk, then every question's
        second-best, ...) so the shared token budget trims ALL questions
        evenly instead of starving the later ones. A chunk chosen for several
        questions appears once, tagged with every question it serves.
        """
        merged, index = [], {}
        depth = max((len(lst) for lst in selected), default=0)
        for rank in range(depth):
            for qi, lst in enumerate(selected, start=1):
                if rank >= len(lst):
                    continue
                chunk = lst[rank]
                key = cls._chunk_key(chunk)
                if key in index:
                    merged[index[key]]["questions"].append(qi)
                    continue
                copy = dict(chunk)
                copy["questions"] = [qi]
                index[key] = len(merged)
                merged.append(copy)
        return merged

    @staticmethod
    def _no_evidence_notes(per_question):
        notes = []
        for entry in per_question:
            if entry["in_context"]:
                continue
            reason = entry.get("abstention_reason") or "no_relevant_documents"
            note = (
                "The verified programme details needed to answer this are not on file."
                if reason == "academic_scope_unavailable"
                else "Relevant passages did not fit in this question's answer context. Do not infer their facts."
                if entry.get("chunks")
                else "No relevant university document was retrieved for this question."
            )
            notes.append(f'<no_documents q="{entry["index"]}">{note}</no_documents>')
        return notes

    def get_multi_context(
        self,
        questions,
        history=None,
        user_role: str = "public",
        academic_scope=None,
        identity=None,
        title_hints=None,
        standalone: bool = True,
    ):
        """Retrieve evidence for several questions and merge it into ONE context.

        Each question is planned, retrieved and reranked on its own, so a
        strong hit for question 1 can never mask a weak-scoring question 2 (a
        single cross-encoder query holding both questions scored every chunk
        against a blend that matched neither).
        """
        questions = [q.strip() for q in (questions or []) if q and q.strip()]
        title_hints = list(title_hints or [])
        title_hints += [None] * (len(questions) - len(title_hints))

        if len(questions) <= 1:
            q = questions[0] if questions else ""
            result = self.get_context(
                q, history, user_role=user_role, academic_scope=academic_scope,
                identity=identity, title_hint=title_hints[0] if title_hints else None,
                standalone=standalone,
            )
            result["questions"] = questions
            result["per_question"] = [{
                "index": 1, "question": q, "chunks": len(result.get("chunks", [])),
                "in_context": bool(result.get("chunks")),
                "abstention_reason": result.get("abstention_reason"),
            }]
            return result

        searches = self._search_many(
            questions, history, user_role, academic_scope, identity, title_hints, standalone
        )

        selected, per_question, plan, pool_total = [], [], {}, 0
        for qi, (q, s) in enumerate(zip(questions, searches), start=1):
            chunks, reason = [], None
            if "error" in s:
                reason = "retrieval_error"
            elif s.get("final") is not None:
                reason = s["final"].get("abstention_reason")
                pool_total += s["final"].get("top_k_before_rerank", 0)
            else:
                info = s["search"]
                pool_total += info["pool_size"]
                plan = plan or info["plan"]
                chunks = self._select_final_chunks(
                    info,
                    academic_scope,
                    top_k_cap=None if info["requires_complete_list"] else MULTI_PER_QUESTION_TOP_K,
                    expand_window=1,
                )
            selected.append(chunks)
            per_question.append({
                "index": qi, "question": q, "chunks": len(chunks),
                "in_context": False, "abstention_reason": reason,
            })

        merged = self._merge_question_chunks(selected)
        any_list = any(
            "search" in s and s["search"]["requires_complete_list"] for s in searches
        )
        built = self.builder.build(
            merged,
            retrieval_intent="general",
            requires_complete_list=any_list,
            widen=True,
            n_questions=len(questions),
        )

        included = [merged[i] for i in built.get("included", range(len(merged)))]
        for entry in per_question:
            entry["in_context"] = any(entry["index"] in c["questions"] for c in included)

        context = built["context"]
        notes = self._no_evidence_notes(per_question)
        if notes:
            context = context[: -len("\n</context>")] + "\n" + "\n".join(notes) + "\n</context>"

        reasons = [e["abstention_reason"] for e in per_question if not e["in_context"]]
        abstention = None
        if not included:
            abstention = (
                "academic_scope_unavailable"
                if reasons and all(r == "academic_scope_unavailable" for r in reasons)
                else "no_relevant_documents"
            )

        result = {
            "query": " | ".join(questions),
            "corrected_query": " | ".join(questions),
            "standalone_query": " ".join(questions),
            "plan": plan,
            "chunks": included,
            "context": context,
            "sources": built["sources"],
            "citation_map": built.get("citation_map", {}),
            "evidence_texts": built.get("evidence_texts", {}),
            "top_k_before_rerank": pool_total,
            "top_k_after_rerank": len(included),
            "questions": questions,
            "per_question": per_question,
        }
        if abstention:
            result["abstention_reason"] = abstention
        return result

    @staticmethod
    def _sigmoid(logit) -> float:
        x = float(logit)
        if x >= 0:
            return 1.0 / (1.0 + math.exp(-x))
        e = math.exp(x)  # x is negative: no overflow, unlike exp(-x)
        return e / (1.0 + e)

    @staticmethod
    def _drop_irrelevant(reranked, requires_complete_list: bool = False):
        """Keep only chunks the cross-encoder considers relevant.

        Two gates, both on the sigmoid of the raw cross-encoder logit (not the
        blended reranked_score, so recency or section boosts can never rescue
        an unrelated chunk):

        1. absolute floor MIN_RELEVANCE_SCORE - nothing clears it means the
           corpus does not answer the question, and AURA abstains;
        2. relative floor - a chunk must reach RELATIVE_RELEVANCE_RATIO of the
           best chunk's probability. Complete-list queries use a looser ratio.

        With quality guards, unscored chunks require lexical eligibility.
        Calibrate both thresholds on the golden set."""
        probs = []
        for chunk in reranked:
            logit = chunk.get("cross_score")
            probs.append((chunk.get('fallback_relevance_score', 0.0)
                          if quality_guards_enabled() else None)
                         if logit is None else RetrievalPipeline._sigmoid(logit))
        scored = [p for p in probs if p is not None]
        best = max(scored) if scored else 0.0
        ratio = LIST_RELATIVE_RELEVANCE_RATIO if requires_complete_list else RELATIVE_RELEVANCE_RATIO
        floor = MIN_RELEVANCE_SCORE
        if best >= MIN_RELEVANCE_SCORE:
            floor = max(floor, ratio * best)
        relevant = [c for c, p in zip(reranked, probs) if p is None or p >= floor]
        # With no model score, prefer a complete lexical match over a partial
        # question frame. Preserve the reranker order within each tier.
        if all(c.get('cross_score') is None for c in relevant):
            relevant.sort(key=lambda c: c.get('fallback_relevance_score', 0.0), reverse=True)
        return relevant

    def _expand_adjacent_chunks(self, candidates, window=1, *, expand_ids=None, neighbor_is_eligible=None):
        """
        Attach neighbouring chunks (window before and after) to each final
        candidate so an answer that spans a chunk boundary stays intact.
        window=2 is used for policy_version queries, whose version-history
        section is often one or two chunks away.

        The matched chunk is kept separately in metadata["core_text"] (with
        "context_before"/"context_after"), so ContextBuilder can trim the
        neighbours first and never cut the text that actually matched.
        Neighbours that are themselves final candidates are skipped to avoid
        sending the same text twice.
        """
        selected = {
            (c.get("metadata", {}).get("document_id"), c.get("metadata", {}).get("chunk_index"))
            for c in candidates
        }
        expanded_candidates = []
        for cand in candidates:
            metadata = cand.get("metadata", {})
            doc_id = metadata.get("document_id")
            chunk_idx = metadata.get("chunk_index")
            if not doc_id or chunk_idx is None or (expand_ids is not None and cand["id"] not in expand_ids):
                expanded_candidates.append(cand)
                continue

            chunk_idx = int(chunk_idx)
            before = []
            after = []
            source_ranges = [metadata]
            for offset in range(window, 0, -1):
                key = (doc_id, chunk_idx - offset)
                prev_chunk = self.chunk_by_coordinate.get(key)
                if prev_chunk and key not in selected and (neighbor_is_eligible is None or neighbor_is_eligible(prev_chunk)):
                    before.append(prev_chunk.get("text", ""))
                    source_ranges.append(prev_chunk)
            for offset in range(1, window + 1):
                key = (doc_id, chunk_idx + offset)
                next_chunk = self.chunk_by_coordinate.get(key)
                if next_chunk and key not in selected and (neighbor_is_eligible is None or neighbor_is_eligible(next_chunk)):
                    after.append(next_chunk.get("text", ""))
                    source_ranges.append(next_chunk)

            core = metadata.get("text", "")
            new_cand = dict(cand)
            new_cand["metadata"] = dict(metadata)
            new_cand["metadata"]["core_text"] = core
            new_cand["metadata"]["context_before"] = "\n\n".join(filter(None, before))
            new_cand["metadata"]["context_after"] = "\n\n".join(filter(None, after))
            new_cand["metadata"]["text"] = "\n\n".join(filter(None, before + [core] + after))
            starts = [m["start_line"] for m in source_ranges if isinstance(m.get("start_line"), (int, float))]
            ends = [m["end_line"] for m in source_ranges if isinstance(m.get("end_line"), (int, float))]
            if starts and ends:
                new_cand["metadata"]["start_line"] = min(starts)
                new_cand["metadata"]["end_line"] = max(ends)
            expanded_candidates.append(new_cand)

        return expanded_candidates

    def _retrieve_dual_path(self, query, plan, allowed_roles=None, academic_scope=None, _skip_recency=False,
                            *, public_programme_search=False):
        from pipeline.retrieval.langchain_retrievers import ScopedSearchRetriever
        search = ScopedSearchRetriever(search=lambda text: self._retrieve_dual_path_impl(
            text, plan, allowed_roles, academic_scope, _skip_recency,
            public_programme_search=public_programme_search,
        ))
        return [doc.metadata["aura_result"] for doc in search.invoke(query)]

    def _retrieve_dual_path_impl(self, query, plan, allowed_roles=None, academic_scope=None, _skip_recency=False,
                                 *, public_programme_search=False):
        """
        Runs dual-path retrieval: Entity Path (BM25 + Semantic fused via RRF) and
        Semantic Path (Top 50 cosine similarity), then combines them by rank.
        """
        # Issue 2 fix: "latest"/"this semester"/... becomes a hard document_year
        # filter applied to both paths below, not just a reranker-side boost.
        recency_filter = None if _skip_recency else self._recency_filter(plan, query)
        if recency_filter:
            logger.info("recency hard filter applied")

        # 1. Entity Path. The student's own programme is added only for
        # programme questions (see PROGRAMME_INTENTS).
        entities = (
            dict(plan.get("scope_entities") or {})
            if plan.get("retrieval_intent") in PROGRAMME_INTENTS
            else {}
        )
        entities.update(plan.get("entities", {}))
        entity_queries = []
        for entity_type, entity_val in entities.items():
            if not entity_val:
                continue
            vals = entity_val if isinstance(entity_val, list) else [entity_val]
            for val in vals:
                val_str = str(val).strip()
                if not val_str:
                    continue
                
                metadata_key = entity_type
                if metadata_key == "semester_roman":
                    # Duplicate of "semester"; a bare "III" query only matches
                    # roman numerals everywhere in the corpus.
                    continue
                if metadata_key == "program_name":
                    canonical_val = self._canonical_program_name(val_str)
                    if canonical_val:
                        entity_queries.append((val_str, {metadata_key: {"$eq": canonical_val}}))
                    else:
                        entity_queries.append((val_str, None))
                elif metadata_key == "semester":
                    # The planner stores an int (3) but chunks store the roman
                    # numeral ("III"), so an exact-match filter never matched.
                    variants = self._canonical_semester_values(val_str)
                    entity_queries.append(
                        (val_str, {"semester": {"$in": variants}} if variants else None)
                    )
                elif metadata_key in ["faculty_name", "event_name", "course_code", "course_name"]:
                    entity_queries.append((val_str, {metadata_key: {"$eq": val_str}}))
                else:
                    entity_queries.append((val_str, None))

        entity_pool = {}
        for ent_text, ent_filter in entity_queries:
            combined_filter = self._combine_filters(
                ent_filter,
                recency_filter,
                {"authorization": {"$in": allowed_roles}} if allowed_roles else None,
                self._academic_scope_filter(academic_scope),
            )

            # Query retriever to get top 3 fused BM25 + dense chunks for this entity
            res_list = self.retriever.retrieve(
                query=ent_text,
                top_k=3,
                metadata_filter=combined_filter,
                allowed_roles=allowed_roles
            )
            if not res_list and ent_filter:
                # Relax the entity clause first but keep the recency hard
                # filter — only the outer retry (below, when the whole dual
                # path comes back empty) drops recency entirely.
                fallback_filter = self._combine_filters(
                    recency_filter,
                    {"authorization": {"$in": allowed_roles}} if allowed_roles else None,
                    self._academic_scope_filter(academic_scope),
                )
                res_list = self.retriever.retrieve(
                    query=ent_text,
                    top_k=3,
                    metadata_filter=fallback_filter,
                    allowed_roles=allowed_roles
                )
            
            for rank, res in enumerate(res_list, start=1):
                chunk_id = res["id"]
                if chunk_id not in entity_pool:
                    entity_pool[chunk_id] = {
                        "chunk": res,
                        "rrf_score": 0.0
                    }
                entity_pool[chunk_id]["rrf_score"] += 1.0 / (60.0 + rank)

        # Full-query lexical (BM25) pass. The per-entity loop above only runs
        # BM25 for planner-extracted entities, so a query that carries strong
        # keyword signal but yields no high-confidence entity (e.g. "what are
        # the hostel rules", "course policy of EL470") reached this pool empty
        # and fusion collapsed to pure dense search — which buries the exact
        # document under near-duplicate chunks. Running BM25 on the raw query
        # and folding it into the same RRF pool restores the lexical half of
        # hybrid retrieval for every query, not just entity queries. The same
        # authorization + academic-scope filter is applied so role/scope
        # gating is never bypassed.
        if getattr(self.retriever, "bm25", None):
            lexical_filter = self._combine_filters(
                {"authorization": {"$in": allowed_roles}} if allowed_roles else None,
                self._academic_scope_filter(academic_scope),
            )
            from .topic_query import lexical_candidates
            lexical_hits = lexical_candidates(
                self.retriever.bm25, query, metadata_filter=lexical_filter, allowed_roles=allowed_roles,
            )
            for rank, res in enumerate(lexical_hits, start=1):
                chunk_id = res["id"]
                if chunk_id not in entity_pool:
                    entity_pool[chunk_id] = {
                        "chunk": res,
                        "rrf_score": 0.0
                    }
                entity_pool[chunk_id]["rrf_score"] += 1.0 / (60.0 + rank)

        entity_list = []
        for chunk_id, info in entity_pool.items():
            chunk_item = dict(info["chunk"])
            chunk_item["entity_score"] = info["rrf_score"]
            entity_list.append(chunk_item)

        # 2. Semantic Path: Top-50 vector search (using the Pinecone index query directly)
        semantic_list = []
        if self.retriever.index is None:
            logger.info("Semantic retrieval disabled because the vector index is unavailable; continuing with entity-path results only.")
        else:
            try:
                query_embedding = self.retriever.embed_query(query)
                if query_embedding is None:
                    raise RuntimeError("Query embedding unavailable")
                
                entity_filter = self._build_metadata_filter(plan)
                # Programme tags on public policies can be incomplete. The entity
                # search still targets the programme while full-query search can
                # recover its policy from the text.
                if public_programme_search and entity_filter and entity_filter.keys() == {"program_name"}:
                    entity_filter = None
                
                logger.debug("semantic metadata filter: %s", entity_filter)

                scatter_filter = self._scatter_gather_filter(plan, query)

                semantic_filter = self._combine_filters(
                    entity_filter,
                    recency_filter,
                    scatter_filter,
                    {"authorization": {"$in": allowed_roles}} if allowed_roles else None,
                    self._academic_scope_filter(academic_scope),
                )
                results = self.retriever.index.query(
                    vector=query_embedding,
                    top_k=50,
                    include_metadata=True,
                    filter=semantic_filter
                )
                matches = list(results.get("matches", []))
                useful_matches = self._eligible_results(
                    [{"metadata": match.get("metadata", {})} for match in matches],
                    academic_scope,
                )
                minimum_useful = min(max(int(plan.get("top_k", 5)), 1), 5)
                if entity_filter and len(useful_matches) < minimum_useful:
                    fallback_filter = self._combine_filters(
                        {"authorization": {"$in": allowed_roles}} if allowed_roles else None,
                        self._academic_scope_filter(academic_scope),
                    )
                    fallback_results = self.retriever.index.query(
                        vector=query_embedding,
                        top_k=50,
                        include_metadata=True,
                        filter=fallback_filter,
                    )
                    seen_match_ids = {match.get("id") for match in matches}
                    matches.extend(
                        match
                        for match in fallback_results.get("matches", [])
                        if match.get("id") not in seen_match_ids
                    )

                for match in matches:
                    semantic_list.append({
                        "id": match["id"],
                        "score": match["score"],
                        "cosine_score": match["score"],
                        "metadata": match["metadata"],
                        "semantic_score": match["score"]
                    })
            except Exception as exc:
                logger.warning("Semantic retrieval failed; continuing without it: %s", exc)
                from pipeline.query_diagnostics import record_degraded
                record_degraded('retrieval.dense_unavailable')

        graph_ranked = []
        if getattr(self, "graph_retriever", None) is not None and graph_lite_enabled():
            try:
                graph_ranked = self.graph_retriever.retrieve(
                    query,
                    entities,
                    allowed_roles=allowed_roles,
                    academic_scope=academic_scope,
                )
            except Exception as exc:
                logger.warning("GraphLite retrieval failed; continuing without it: %s", exc)

        logger.debug(
            "fusion inputs dense=%d lexical=%d graph=%d",
            len(semantic_list),
            len(entity_list),
            len(graph_ranked),
        )

        # 3. Reciprocal Rank Fusion (replaces Min-Max 50/50 which inflated single
        # weak lexical or dense hits to normalized_score=1.0).
        entity_ranked = sorted(entity_list, key=lambda c: c.get("entity_score", 0.0), reverse=True)
        semantic_ranked = sorted(semantic_list, key=lambda c: c.get("semantic_score", 0.0), reverse=True)
        rrf_k = 60.0
        fused_pool = {}
        for rank, c in enumerate(entity_ranked, start=1):
            chunk_id = c["id"]
            fused_pool[chunk_id] = {
                "id": chunk_id,
                "metadata": c["metadata"],
                "score": c.get("score", 0.0),
                "cosine_score": c.get("cosine_score", 0.0),
                "fusion_score": 1.0 / (rrf_k + rank),
            }
        for rank, c in enumerate(semantic_ranked, start=1):
            chunk_id = c["id"]
            rrf_add = 1.0 / (rrf_k + rank)
            if chunk_id not in fused_pool:
                fused_pool[chunk_id] = {
                    "id": chunk_id,
                    "metadata": c["metadata"],
                    "score": c.get("score", 0.0),
                    "cosine_score": c.get("cosine_score", 0.0),
                    "fusion_score": rrf_add,
                }
            else:
                fused_pool[chunk_id]["fusion_score"] += rrf_add
                fused_pool[chunk_id]["cosine_score"] = c.get("cosine_score", 0.0)
        for rank, c in enumerate(graph_ranked, start=1):
            chunk_id = c["id"]
            rrf_add = 1.0 / (rrf_k + rank)
            if chunk_id not in fused_pool:
                fused_pool[chunk_id] = {
                    "id": chunk_id,
                    "metadata": c["metadata"],
                    "score": c.get("score", 0.0),
                    "cosine_score": c.get("cosine_score", 0.0),
                    "fusion_score": rrf_add,
                    "graph_hop": c.get("graph_hop"),
                    "graph_path": c.get("graph_path"),
                }
            else:
                fused_pool[chunk_id]["fusion_score"] += rrf_add
                if c.get("graph_hop") is not None:
                    fused_pool[chunk_id]["graph_hop"] = c["graph_hop"]
                    fused_pool[chunk_id]["graph_path"] = c.get("graph_path")

        final_candidates = list(fused_pool.values())
        for candidate in final_candidates:
            candidate["rrf_score"] = candidate["fusion_score"]

        # Sort candidates by final fusion score descending
        final_candidates.sort(key=lambda x: x["fusion_score"], reverse=True)
        eligible = self._eligible_results(final_candidates, academic_scope)

        # Issue 2 fix: the hard recency filter can legitimately zero out a
        # pool if year-tagging is incomplete for this document type. Rather
        # than surface "no results" to the user, retry once without it —
        # this is the ONLY point recency is dropped entirely; every filter
        # above this still preferred it first.
        if not eligible and recency_filter and not _skip_recency:
            logger.info(
                "Recency filter returned zero candidates, retrying without it.",
            )
            return self._retrieve_dual_path(
                query, plan, allowed_roles=allowed_roles, academic_scope=academic_scope, _skip_recency=True,
                public_programme_search=public_programme_search,
            )

        return eligible
