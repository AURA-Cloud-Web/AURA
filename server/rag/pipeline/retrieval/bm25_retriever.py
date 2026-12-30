from pipeline.performance.profiling import profiled
import json
import logging
import operator
import os
import re
from array import array
from collections import OrderedDict, defaultdict

import numpy as np
from rank_bm25 import BM25Okapi

from .compact_index import CompactBM25Okapi, PackedTexts, release_free_memory
from .section_intent import requested_sections, section_names, section_preference, title_aliases
from .abbreviations import definitions, requested_abbreviation
from .word_forms import normalize_degrees, word_root
from .service_hours import hours_rank, hours_request, schedule_fields
from .course_codes import declared_codes, normalize_codes, prefer_course_offerings, referenced_codes

logger = logging.getLogger(__name__)


HEADING_FIELDS = ("title", "h1", "h2", "h3")
_RANGE_OPERATORS = {"$gt": operator.gt, "$gte": operator.ge, "$lt": operator.lt, "$lte": operator.le}
_FIELD_OPERATORS = {"$eq", "$ne", "$in", "$nin", "$exists", *_RANGE_OPERATORS}


# Distinct access filters remembered per corpus, at 4 bytes per passage each.
_MAX_CACHED_FILTERS = 32

# One value per passage, so pooling them would only cost time.
_UNIQUE_KEYS = frozenset({"text", "chunk_id"})


def _load_compact_json_array(path):
    """Stream-decode a large JSON array without buffering the file or repeating strings.

    The corpus repeats ~50 field names and a few thousand titles, faculty names
    and paths across every passage. Equal strings are stored once; lists stay
    separate objects. The result equals json.load's.
    """
    pool = {}

    def compact(value):
        if isinstance(value, str):
            return pool.setdefault(value, value)
        if isinstance(value, list):
            return [compact(item) for item in value][:]
        return value

    decoder = json.JSONDecoder(object_pairs_hook=lambda pairs: {
        pool.setdefault(key, key): value if key in _UNIQUE_KEYS else compact(value) for key, value in pairs
    })
    chunks = []
    buf = ""
    idx = 0
    started = False
    with open(path, "r", encoding="utf-8") as f:
        while True:
            while idx < len(buf) and (buf[idx].isspace() or (started and buf[idx] == ",")):
                idx += 1
            if not started:
                if idx < len(buf):
                    if buf[idx] != "[":
                        raise ValueError(f"Expected JSON array in {path}")
                    started = True
                    idx += 1
                    continue
            elif idx < len(buf) and buf[idx] == "]":
                break
            if idx >= len(buf):
                more = f.read(262_144)
                if not more:
                    break
                buf = more
                idx = 0
                continue
            try:
                obj, next_idx = decoder.raw_decode(buf, idx)
            except json.JSONDecodeError:
                more = f.read(262_144)
                if not more:
                    raise
                buf = buf[idx:] + more
                idx = 0
                continue
            chunks.append(obj)
            idx = next_idx
            if idx >= 131_072:
                buf = buf[idx:]
                idx = 0
    return chunks


class BM25Retriever:

    def __init__(self, metadata_path):
        self.metadata_path = metadata_path
        self._metadata_mtime = None
        self._corpus_view = None
        self._compact = os.getenv("AURA_COMPACT_BM25", "false").lower() == "true"
        # Security: DISABLE_DLS_FILTER / DISABLE_PINECONE_DLS_FILTER strip the
        # "authorization" clause from every BM25 metadata filter below, which
        # means a request would no longer be scoped to the roles it's allowed
        # to see. This exists for local evaluation only (see RAG_Coverage_Report
        # Aug 2026), where the eval harness has no real caller identity to
        # filter on. It must NEVER be true in a real deployment. Logged loudly
        # and exactly once at startup (not per-query, to avoid log-flooding)
        # so an accidental production misconfiguration is visible immediately
        # in logs/monitoring instead of silently serving out-of-scope documents.
        if (
            os.getenv("DISABLE_DLS_FILTER", "false").lower() == "true"
            or os.getenv("DISABLE_PINECONE_DLS_FILTER", "false").lower() == "true"
        ):
            logger.warning(
                "SECURITY: DISABLE_DLS_FILTER/DISABLE_PINECONE_DLS_FILTER is "
                "TRUE — BM25 retrieval is bypassing role-based authorization "
                "filtering. This must only ever be set for local evaluation, "
                "never in a real deployment."
            )
        self.rebuild_index()

    def rebuild_index(self):
        if self._compact and os.path.getsize(self.metadata_path) > 1_048_576:
            chunks = _load_compact_json_array(self.metadata_path)
        else:
            with open(
                self.metadata_path,
                "r",
                encoding="utf-8"
            ) as f:

                chunks = json.load(f)

        known_codes = {code for chunk in chunks for code in declared_codes(chunk)}
        definition_postings = defaultdict(list)
        section_postings = defaultdict(lambda: array("I"))
        alias_postings = defaultdict(lambda: array("I"))
        heading_postings = defaultdict(lambda: array("I"))

        schedule_index = {}

        def tokenized_chunks():
            for index, chunk in enumerate(chunks):
                if fields := schedule_fields(chunk):
                    schedule_index[index] = fields
                for abbreviation in set(definitions(chunk.get("text") or "")):
                    definition_postings[abbreviation].append(index)
                for name in section_names(chunk):
                    section_postings[name].append(index)
                for alias in title_aliases(chunk.get("title") or ""):
                    alias_postings[alias].append(index)
                headings = " ".join(str(chunk.get(field) or "") for field in HEADING_FIELDS)
                for term in self.distinct_terms(normalize_codes(headings, known_codes)):
                    heading_postings[term].append(index)
                text = normalize_codes(self._build_text(chunk), known_codes)
                # Cached for phrase-adjacency boosting in retrieve().
                add_text(text.lower())
                yield self._tokenize(text)

        # Compact mode streams each passage into arrays; see compact_index.py.
        chunk_texts_lower = PackedTexts() if self._compact else []
        add_text = chunk_texts_lower.append
        corpus = tokenized_chunks()
        self.chunks = chunks
        self.bm25 = CompactBM25Okapi(corpus) if self._compact else BM25Okapi(list(corpus))
        self._chunk_texts_lower = chunk_texts_lower
        variants = defaultdict(list)
        for token in self.bm25.idf:
            if token.isalpha() and len(token) > 3:
                variants[word_root(token)].append(token)
        # Single-member families never produce an alternate word (word != token).
        self._word_variants = {
            root: sorted(words, key=lambda word: (len(word), word))
            for root, words in variants.items()
            if len(words) > 1
        }
        del variants
        self.schedule_index = schedule_index
        self._definition_postings = dict(definition_postings)
        self._section_postings = dict(section_postings)
        self._alias_postings = dict(alias_postings)
        self._heading_postings = dict(heading_postings)
        self._known_codes = known_codes
        if self._compact:
            release_free_memory()
        try:
            self._metadata_mtime = os.path.getmtime(self.metadata_path)
        except OSError:
            self._metadata_mtime = None

    def topic_terms(self, text):
        """Prefer an indexed action noun in the secondary view of a reporting question."""
        def nominal(match):
            word = match[0]
            variants = self._word_variants.get(word_root(word), ())
            return next((form for form in variants if form.endswith("tion")), word)

        return re.sub(r"\b[a-z]{3,}es\b", nominal, text)

    def _refresh_if_stale(self):
        # Fix P3 (rag_debug_report Stage: BM25, Bug 1): the index was only
        # ever built once, at process startup. New documents ingested after
        # that point never entered BM25 scoring until the process restarted,
        # so BM25 silently drifted out of sync with Pinecone/metadata.json.
        # Cheap mtime check on every retrieve() call keeps it current without
        # needing a separate scheduler process; ingestion writes a new
        # metadata.json file (or bumps its mtime) whenever it runs.
        try:
            current_mtime = os.path.getmtime(self.metadata_path)
        except OSError:
            return
        if self._metadata_mtime is None or current_mtime > self._metadata_mtime:
            logger.info(
                "bm25_retriever: metadata_path changed (mtime %s -> %s), rebuilding index",
                self._metadata_mtime, current_mtime
            )
            self.rebuild_index()

    def _build_text(
        self,
        chunk
    ):

        parts = [

            chunk.get(
                "faculty_name",
                ""
            ),

            chunk.get(
                "program_name",
                ""
            ),

            chunk.get(
                "event_name",
                ""
            ),

            chunk.get(
                "title",
                ""
            ),

            chunk.get(
                "h1",
                ""
            ),

            chunk.get(
                "h2",
                ""
            ),

            chunk.get(
                "h3",
                ""
            ),

            chunk.get(
                "text",
                ""
            ),
            
            chunk.get(
                "semester",
                ""
            ),

            chunk.get(
                "course_code",
                ""
            ),

            chunk.get(
                "course_name",
                ""
            ),

            chunk.get(
                "course_type",
                ""
            ),

            chunk.get(
                "credits",
                ""
            )

        ]

        return " ".join(
            str(x)
            for x in parts
            if x
        )
    
    # Fix #12: expanded from 12 words to a comprehensive English stopword
    # list. Common query tokens like "which", "when", "where", "tell",
    # "about", "with" were previously polluting BM25 term frequencies.
    STOPWORDS = {
        # question words
        "what", "which", "who", "whom", "whose", "when", "where", "why", "how",
        # articles / determiners
        "a", "an", "the", "this", "that", "these", "those",
        # prepositions
        "in", "of", "for", "to", "at", "by", "from", "with", "about",
        "into", "through", "during", "before", "after", "above", "below",
        "between", "out", "off", "over", "under", "again", "on", "up",
        # conjunctions
        "and", "or", "but", "so", "yet", "nor", "both", "either",
        # auxiliaries / copulas
        "is", "are", "was", "were", "be", "been", "being",
        "has", "have", "had", "do", "does", "did",
        "will", "would", "shall", "should", "may", "might", "must",
        "can", "could",
        # pronouns
        "i", "me", "my", "myself", "we", "our", "ours", "ourselves",
        "you", "your", "yours", "he", "him", "his", "she", "her", "hers",
        "it", "its", "they", "them", "their", "theirs",
        # common filler verbs / adverbs
        "tell", "give", "show", "get", "let", "make", "know", "see",
        "also", "just", "very", "more", "all", "any", "some", "no",
        "not", "only", "same", "than", "then", "too", "own", "such",
        # misc
        "please", "like", "list", "need", "want", "find", "look",
    }


    @classmethod
    def _tokenize(cls, text):
        tokens = re.findall(
            r"[A-Za-z0-9_-]+",
            normalize_degrees(text.lower())
        )

        return [
            token
            for token in tokens
            if token not in cls.STOPWORDS
        ]

    @classmethod
    def distinct_terms(cls, text):
        return set(cls._tokenize(text))

    # Fix BM-PHRASE: plain BM25 treats "sports officer" as two independent
    # bag-of-words tokens with no notion that they belong together, so a
    # chunk that just happens to score well on "sports" alone (e.g. Sports
    # Committee docs) can outrank the one chunk that actually contains the
    # adjacent phrase "Sports Officer". We never want a multi-word query
    # phrase silently split into independent terms UNLESS the user actually
    # joined two separate asks with "and"/"or" (e.g. "sports and cultural
    # committee" — genuinely two different lookups). Everything else (a
    # compound noun phrase like "sports officer") should stay together and
    # get priority for chunks containing it as an adjacent phrase, then
    # fall back to individual-word credit only when no phrase match exists.
    _CONJUNCTIONS = {"and", "or"}

    # Phrase-match bonus is expressed as a fraction of the query's own top
    # raw BM25 score (computed per-query in retrieve()) rather than a fixed
    # constant, so it scales sensibly regardless of corpus size or a given
    # query's overall term rarity/frequency.
    _PHRASE_MATCH_BONUS_FRAC = 0.35
    _WORD_MATCH_BONUS_FRAC = 0.08

    def _phrase_segments(
        self,
        query
    ):
        """
        Split the raw query into segments only at an explicit conjunction
        word ("and"/"or"). Each segment keeps its content words in their
        original left-to-right order — this is what lets a segment like
        ["sports", "officer"] be checked as one adjacent phrase, not two
        independently-splittable terms.
        """

        raw_tokens = re.findall(
            r"[A-Za-z0-9_-]+",
            (query or "").lower()
        )

        segments = []
        current = []

        for tok in raw_tokens:
            if tok in self._CONJUNCTIONS:
                if current:
                    segments.append(current)
                current = []
            else:
                current.append(tok)

        if current:
            segments.append(current)

        return segments

    def _compile_phrase_segments(self, segments):
        """Pre-compile per-segment phrase and word-boundary regexes once per query."""
        compiled = []
        for seg in segments:
            content_words = [w for w in seg if w not in self.STOPWORDS]
            if not content_words:
                continue
            phrase = " ".join(content_words) if len(content_words) >= 2 else None
            word_patterns = [(w, re.compile(rf"\b{re.escape(w)}\b")) for w in content_words]
            compiled.append((phrase, word_patterns))
        return compiled

    def _phrase_boost_compiled(self, chunk_text_lower, compiled_segments, bonus_unit):
        bonus = 0.0
        phrase_bonus = bonus_unit * self._PHRASE_MATCH_BONUS_FRAC
        word_bonus = bonus_unit * self._WORD_MATCH_BONUS_FRAC
        for phrase, word_patterns in compiled_segments:
            if phrase is not None and phrase in chunk_text_lower:
                bonus += phrase_bonus
                continue
            for w, pattern in word_patterns:
                if w in chunk_text_lower and pattern.search(chunk_text_lower):
                    bonus += word_bonus
        return bonus

    def _phrase_boost(
        self,
        chunk_text_lower,
        segments,
        bonus_unit,
    ):
        """
        Additive ranking nudge (not a replacement for the real BM25 score):
        for each conjunction-delimited segment, priority is —
          1. the full segment as one adjacent phrase ("sports officer")
          2. only if that phrase is absent, smaller credit per individual
             content word in the segment that the chunk does contain
        so a chunk containing the aligned phrase is always preferred over
        one that only contains the words scattered independently.
        """
        return self._phrase_boost_compiled(
            chunk_text_lower,
            self._compile_phrase_segments(segments),
            bonus_unit,
        )

    @staticmethod
    def _strip_auth_filter(metadata_filter):
        if not isinstance(metadata_filter, dict):
            return metadata_filter
        nf = {}
        for k, v in metadata_filter.items():
            if k == "authorization":
                continue
            if k in ("$and", "$or"):
                nl = [BM25Retriever._strip_auth_filter(x) for x in v]
                nl = [x for x in nl if x]
                if nl:
                    nf[k] = nl
            else:
                nf[k] = v
        return nf

    def _matches_filter(
        self,
        chunk,
        metadata_filter,
        _check_env=True,
    ):
        if _check_env and (
            os.getenv("DISABLE_DLS_FILTER", "false").lower() == "true"
            or os.getenv("DISABLE_PINECONE_DLS_FILTER", "false").lower() == "true"
        ):
            metadata_filter = self._strip_auth_filter(metadata_filter)

        if not metadata_filter:
            return True

        if "$and" in metadata_filter:

            return all(

                self._matches_filter(
                    chunk,
                    condition,
                    _check_env=False,
                )

                for condition in metadata_filter["$and"]

            )

        if "$or" in metadata_filter:

            return any(

                self._matches_filter(
                    chunk,
                    condition,
                    _check_env=False,
                )

                for condition in metadata_filter["$or"]

            )

        if "$not" in metadata_filter:
            return not self._matches_filter(chunk, metadata_filter["$not"], _check_env=False)

        for key, condition in metadata_filter.items():

            if _check_env and key == "authorization" and os.environ.get("DISABLE_DLS_FILTER", "").lower() == "true":
                continue

            value = chunk.get(key)
            codes = declared_codes(chunk) if key == "course_code" else ()
            if not isinstance(condition, dict):
                if value != condition and not (isinstance(condition, str) and condition in codes):
                    return False
                continue

            if not all(op in _FIELD_OPERATORS for op in condition):
                unknown = condition.keys() - _FIELD_OPERATORS
                raise ValueError(f"Unsupported BM25 filter operator(s): {', '.join(sorted(unknown))}")

            values = value if isinstance(value, list) else (value,)
            for op, target in condition.items():
                if op == "$exists":
                    if (key in chunk and value is not None) != target:
                        return False
                elif op in _RANGE_OPERATORS:
                    if type(value) not in (int, float) or type(target) not in (int, float):
                        return False
                    if not _RANGE_OPERATORS[op](value, target):
                        return False
                elif op in {"$eq", "$ne"}:
                    matched = value == target or (isinstance(target, str) and target in codes)
                    if op == "$ne" and isinstance(value, list):
                        matched = matched or target in value
                    if matched != (op == "$eq"):
                        return False
                else:
                    matched = any(item in target for item in values) or (bool(codes) and any(c in target for c in codes))
                    if matched != (op == "$in"):
                        return False

        return True


    def _view(self):
        """Bind source postings, sibling IDs and filter cache to one corpus snapshot."""
        view, chunks = self._corpus_view, self.chunks
        if view is None or view[0] is not chunks:
            numbers = {}
            paths = np.array([numbers.setdefault(path, len(numbers)) if path else -1
                              for path in (chunk.get("relative_path") for chunk in chunks)], dtype=np.int32)
            from .source_index import SourceIndex
            view = self._corpus_view = (chunks, paths, OrderedDict(), SourceIndex(chunks))
        return view

    def _candidates(self, metadata_filter, folders=()):
        """Indices of the passages this filter allows, in corpus order.

        The same few access filters arrive with every search, so each result is
        kept until the corpus is reloaded. The key is the whole filter.
        """
        chunks, _, cached, sources = self._view()
        if not metadata_filter and not folders:
            return np.arange(len(chunks))
        try:
            key = json.dumps((metadata_filter, folders), sort_keys=True)
        except (TypeError, ValueError):
            key = None
        found = cached.get(key) if key is not None else None
        if found is None:
            rows = sources.candidates(metadata_filter, folders)
            if rows is None:
                rows = range(len(chunks))
            found = np.array([idx for idx in rows
                              if self._matches_filter(chunks[idx], metadata_filter, _check_env=False)], dtype=np.uint32)
            if key is not None:
                cached[key] = found
                if len(cached) > _MAX_CACHED_FILTERS:
                    cached.popitem(last=False)
        return found

    @staticmethod
    def _best(scores, candidates, count):
        """The highest-scoring candidates; equal scores keep corpus order."""
        return candidates[np.argsort(-scores[candidates], kind="stable")[:count]].tolist()

    _SIBLING_SCORE_FACTOR = 0.85

    def _discount_sibling_passages(self, scores, candidate_indices):
        paths = self._view()[1]
        indices = np.asarray(candidate_indices, dtype=np.intp)
        indices = indices[(scores[indices] > 0) & (paths[indices] >= 0)]
        if not len(indices):
            return
        # Group by document, best passage first, and number each group from 0.
        indices = indices[np.lexsort((-scores[indices], paths[indices]))]
        position = np.arange(len(indices))
        first = np.concatenate(([True], np.diff(paths[indices]) != 0))
        doc_rank = position - np.maximum.accumulate(np.where(first, position, 0))
        factors = np.array([1.0] + [self._SIBLING_SCORE_FACTOR ** exp for exp in (1, 1, 1, 1, 2, 3, 4, 5, 6)])
        scores[indices] *= factors[np.minimum(doc_rank, 9)]

    def _phrase_bonuses(self, compiled_segments, bonus_unit):
        """_phrase_boost_compiled for every passage at once, from the packed texts."""
        bonus = np.zeros(len(self._chunk_texts_lower))
        for phrase, word_patterns in compiled_segments:
            has_phrase = np.zeros(len(bonus), dtype=bool)
            if phrase is not None:
                has_phrase[self._chunk_texts_lower.containing(phrase)] = True
                bonus[has_phrase] += bonus_unit * self._PHRASE_MATCH_BONUS_FRAC
            for word, _ in word_patterns:
                found = self._chunk_texts_lower.containing(word, whole_word=True)
                bonus[found[~has_phrase[found]]] += bonus_unit * self._WORD_MATCH_BONUS_FRAC
        return bonus

    def course_overviews(self, filters):
        """Enumerate authorized overview rows even when no query token is exact."""
        self._refresh_if_stale()
        return [
            {"id": row["chunk_id"], "score": 1.0, "metadata": row}
            for row in self.chunks
            if row.get("h2") == "Course Overview"
            and (row.get("relative_path") or "").startswith("data/academics/course policies/")
            and self._matches_filter(row, filters, _check_env=False)
        ]

    @profiled("bm25_search")
    def retrieve(
        self,
        query,
        top_k=10,
        metadata_filter=None,
        allowed_roles=None,
        *,
        folders=(),
    ):

        self._refresh_if_stale()

        query = normalize_codes(query, self._known_codes)
        query_tokens = (
            self._tokenize(query)
        )

        if metadata_filter and (
            os.getenv("DISABLE_DLS_FILTER", "false").lower() == "true"
            or os.getenv("DISABLE_PINECONE_DLS_FILTER", "false").lower() == "true"
        ):
            metadata_filter = self._strip_auth_filter(metadata_filter)

        candidate_indices = self._candidates(metadata_filter, folders)
        if not len(candidate_indices):
            return []

        scores = (
            self.bm25.get_scores(
                query_tokens
            )
        )

        # Keep exact words at full strength. Share a bounded secondary score
        # across their inflections so a larger word family has no extra weight.
        for token in dict.fromkeys(query_tokens):
            if not token.isalpha() or len(token) <= 3:
                continue
            forms = [word for word in self._word_variants.get(word_root(token), ())
                     if word != token][:3]
            if forms:
                scores += (0.4 / len(forms)) * self.bm25.get_scores(forms)

        # Fix BM-PHRASE: nudge ranking toward chunks that contain the
        # query's words together as an adjacent phrase (e.g. "sports
        # officer") over chunks that only match the words independently —
        # see _phrase_boost/_phrase_segments docstrings. Only bother when
        # the query actually has a real multi-word segment; a single-word
        # query gets no boost since there's no phrase to prioritize.
        compiled_segments = self._compile_phrase_segments(self._phrase_segments(query))
        has_multiword_segment = any(phrase is not None for phrase, _ in compiled_segments)

        if has_multiword_segment:
            raw_max = float(scores.max()) if len(scores) else 0.0
            if raw_max > 0.0:
                if self._compact:
                    bonuses = self._phrase_bonuses(compiled_segments, raw_max)
                    scores[candidate_indices] += bonuses[candidate_indices]
                else:
                    for idx in candidate_indices:
                        bonus = self._phrase_boost_compiled(
                            self._chunk_texts_lower[idx],
                            compiled_segments,
                            raw_max,
                        )
                        if bonus:
                            scores[idx] += bonus

        # A heading names the subject of a passage. Weight its coverage by
        # corpus IDF so one generic heading word in a longer question has
        # little influence. Repeated terms across nested headings count once.
        term_weights = {term: max(0.0, self.bm25.idf.get(term, 0.0))
                        for term in dict.fromkeys(query_tokens)}
        total_weight = sum(term_weights.values())
        if total_weight:
            heading_mass = np.zeros_like(scores)
            for term, weight in term_weights.items():
                indices = self._heading_postings.get(term)
                if indices is not None:
                    heading_mass[np.frombuffer(indices, dtype=np.uintc)] += weight
            scores += heading_mass * (heading_mass / total_weight)

        for term, weight in term_weights.items():
            if term in self._alias_postings:
                indices = self._alias_postings[term]
                # A compact spelling may exist only in the query.
                if term not in self.bm25.idf:
                    weight = np.log((len(self.chunks) + 1) / (len(indices) + 0.5))
                scores[np.frombuffer(indices, dtype=np.uintc)] += 2 * weight

        # Require the complete parent name as well as the requested field.
        # A generic section on an unrelated document gets no extra weight.
        sections = requested_sections(query)
        if sections:
            terms = set(query_tokens)
            matching = {idx for name in sections for idx in self._section_postings.get(name, ())}
            for idx in matching:
                chunk = self.chunks[idx]
                if scores[idx] <= 0:
                    continue
                for key in ("title", "h1"):
                    parent = self.distinct_terms(chunk.get(key) or "")
                    if len(parent) >= 2 and parent <= terms:
                        scores[idx] += sum(term_weights[t] for t in parent)
                        break

        # Score only a bounded shortlist and keep all access filters intact.
        # Inherited titles can otherwise crowd out the actual answer.
        from .relevance import answer_matcher, fallback_relevance
        matches = answer_matcher(query)
        preference = section_preference(query)
        if matches or preference:
            shortlist = self._best(scores, candidate_indices, 150)
            for idx in shortlist:
                chunk = self.chunks[idx]
                if preference:
                    scores[idx] *= preference(chunk)
                if matches and scores[idx] > 0 and matches(chunk):
                    scores[idx] *= 1.0 + 0.5 * fallback_relevance(query, chunk)

        request = hours_request(query)
        if request:
            bonus = float(scores[candidate_indices].max()) + 1.0
            # Only candidate_indices participate in final selection.
            for idx, fields in self.schedule_index.items():
                scores[idx] += bonus * hours_rank(request, fields)

        abbreviation = requested_abbreviation(query)
        if abbreviation in self._definition_postings:
            scores[self._definition_postings[abbreviation]] += float(scores.max()) + 1.0

        # Keep each source's best passage at full strength. A modest discount
        # on its additional passages lets a comparably relevant second source
        # reach the reranker, while a much stronger sibling still ranks ahead.
        self._discount_sibling_passages(scores, candidate_indices)

        # Leave room for another offering even when only one hit is requested.
        pool_size = max(top_k, 32) if referenced_codes(query, self._known_codes) else top_k
        ranked_indices = self._best(scores, candidate_indices[scores[candidate_indices] > 0.0], pool_size)

        results = []

        max_score = max(scores[i] for i in ranked_indices) if ranked_indices else 0.0

        for idx in ranked_indices:
            raw_score = float(scores[idx])
            norm_score = raw_score / max_score if max_score > 0.0 else 0.0

            results.append({

                "id":
                    self.chunks[idx][
                        "chunk_id"
                    ],

                "score":
                    norm_score,

                "metadata":
                    self.chunks[idx]
            })

        return prefer_course_offerings(query, results)[:top_k]


def heading_rank_factor(query_terms, metadata):
    """Give a close relevance tie to a heading that names the entire query subject."""
    if not query_terms:
        return 1.0
    specificity = 0.0
    for field in HEADING_FIELDS:
        terms = BM25Retriever.distinct_terms(str(metadata.get(field) or ""))
        if query_terms <= terms:
            specificity = max(specificity, len(query_terms) / len(terms))
    # At most a 10% preference; a much better semantic match still wins.
    return 1.0 + 0.1 * specificity
