import heapq
import json
import logging
import os
import re
import sys
from array import array
from collections import defaultdict

import numpy as np
from rank_bm25 import BM25Okapi

from .abbreviations import definitions, requested_abbreviation
from .word_forms import word_root
from .course_codes import declared_codes, normalize_codes

logger = logging.getLogger(__name__)


HEADING_FIELDS = ("title", "h1", "h2", "h3")


class BM25Retriever:

    def __init__(self, metadata_path):
        self.metadata_path = metadata_path
        self._metadata_mtime = None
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
        with open(
            self.metadata_path,
            "r",
            encoding="utf-8"
        ) as f:

            chunks = json.load(f)

        known_codes = {code for chunk in chunks for code in declared_codes(chunk)}
        definition_postings = defaultdict(list)
        chunk_texts_lower = []
        heading_postings = defaultdict(lambda: array("I"))

        def tokenized_chunks():
            for index, chunk in enumerate(chunks):
                for abbreviation in set(definitions(chunk.get("text") or "")):
                    definition_postings[abbreviation].append(index)
                headings = " ".join(str(chunk.get(field) or "") for field in HEADING_FIELDS)
                for term in self.distinct_terms(normalize_codes(headings, known_codes)):
                    heading_postings[term].append(index)
                text = normalize_codes(self._build_text(chunk), known_codes)
                # Cached for phrase-adjacency boosting in retrieve().
                chunk_texts_lower.append(text.lower())
                tokens = self._tokenize(text)
                if self._compact:
                    # Per-document frequency maps retain these strings. Share
                    # equal vocabulary terms instead of retaining a copy in
                    # every document; string values and scoring stay identical.
                    tokens = [sys.intern(token) for token in tokens]
                yield tokens

        self.chunks = chunks
        self._chunk_texts_lower = chunk_texts_lower
        # rank_bm25 consumes its input once. Streaming avoids keeping the full
        # token corpus alive alongside all the frequency maps during startup.
        corpus = tokenized_chunks()
        if not self._compact:
            corpus = list(corpus)
        self.bm25 = BM25Okapi(
            corpus
        )
        variants = defaultdict(list)
        for token in self.bm25.idf:
            if token.isalpha() and len(token) > 3:
                variants[word_root(token)].append(token)
        self._word_variants = {
            root: sorted(words, key=lambda word: (len(word), word))
            for root, words in variants.items()
        }
        self._definition_postings = dict(definition_postings)
        self._heading_postings = dict(heading_postings)
        self._known_codes = known_codes
        try:
            self._metadata_mtime = os.path.getmtime(self.metadata_path)
        except OSError:
            self._metadata_mtime = None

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
            text.lower()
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

        bonus = 0.0

        for seg in segments:

            content_words = [
                w for w in seg if w not in self.STOPWORDS
            ]

            if not content_words:
                continue

            if len(content_words) >= 2:
                phrase = " ".join(content_words)
                if phrase in chunk_text_lower:
                    bonus += bonus_unit * self._PHRASE_MATCH_BONUS_FRAC
                    continue  # phrase match already covers these words

            for w in content_words:
                if re.search(rf"\b{re.escape(w)}\b", chunk_text_lower):
                    bonus += bonus_unit * self._WORD_MATCH_BONUS_FRAC

        return bonus

    
    def _matches_filter(
        self,
        chunk,
        metadata_filter
    ):
        if os.getenv("DISABLE_DLS_FILTER", "false").lower() == "true" or os.getenv("DISABLE_PINECONE_DLS_FILTER", "false").lower() == "true":
            def strip_auth(f):
                if not isinstance(f, dict): return f
                nf = {}
                for k, v in f.items():
                    if k == "authorization": continue
                    elif k in ["$and", "$or"]:
                        nl = [strip_auth(x) for x in v]
                        nl = [x for x in nl if x]
                        if nl: nf[k] = nl
                    else:
                        nf[k] = v
                return nf
            metadata_filter = strip_auth(metadata_filter)

        if not metadata_filter:
            return True

        if "$and" in metadata_filter:

            return all(

                self._matches_filter(
                    chunk,
                    condition
                )

                for condition in metadata_filter["$and"]

            )

        if "$or" in metadata_filter:

            return any(

                self._matches_filter(
                    chunk,
                    condition
                )

                for condition in metadata_filter["$or"]

            )

        if "$not" in metadata_filter:
            return not self._matches_filter(chunk, metadata_filter["$not"])

        for key, condition in metadata_filter.items():

            if key == "authorization" and os.environ.get("DISABLE_DLS_FILTER", "").lower() == "true":
                continue

            if isinstance(condition, dict):

                if "$eq" in condition:
                    target = condition["$eq"]
                    if chunk.get(key) != target:
                        if not (key == "course_code" and isinstance(target, str) and target in declared_codes(chunk)):
                            return False

                elif "$ne" in condition:
                    target = condition["$ne"]
                    if chunk.get(key) == target:
                        return False
                    if key == "course_code" and isinstance(target, str) and target in declared_codes(chunk):
                        return False

                # Fix BM1: $in operator was not handled. When the retrieval
                # pipeline builds a multi-value filter (e.g. two programs in a
                # comparison query), it uses {"program_name": {"$in": [v1, v2]}}.
                # BM25 previously fell through to the outer else branch and
                # compared the chunk's string value to the dict object → always
                # False → zero BM25 results for all multi-program queries.
                elif "$in" in condition:
                    allowed = condition["$in"]
                    val = chunk.get(key)
                    if isinstance(val, list):
                        matched = any(v in allowed for v in val)
                    else:
                        matched = val in allowed
                    if not matched and key == "course_code":
                        matched = bool(declared_codes(chunk).intersection(str(v) for v in allowed))
                    if not matched:
                        return False

                elif "$nin" in condition:
                    forbidden = condition["$nin"]
                    val = chunk.get(key)
                    if isinstance(val, list):
                        if any(v in forbidden for v in val):
                            return False
                    elif val in forbidden:
                        return False
                    if key == "course_code" and declared_codes(chunk).intersection(str(v) for v in forbidden):
                        return False

                elif "$gt" in condition:
                    value = chunk.get(key)
                    if not isinstance(value, (int, float)) or value <= condition["$gt"]:
                        return False

                elif "$gte" in condition:
                    value = chunk.get(key)
                    if not isinstance(value, (int, float)) or value < condition["$gte"]:
                        return False

                elif "$lt" in condition:
                    value = chunk.get(key)
                    if not isinstance(value, (int, float)) or value >= condition["$lt"]:
                        return False

                elif "$lte" in condition:
                    value = chunk.get(key)
                    if not isinstance(value, (int, float)) or value > condition["$lte"]:
                        return False

                else:
                    return False

            else:

                if chunk.get(key) != condition:
                    if key == "course_code" and isinstance(condition, str) and condition in declared_codes(chunk):
                        continue
                    return False

        return True


    _SIBLING_SCORE_FACTOR = 0.85

    def _discount_sibling_passages(self, scores, candidate_indices):
        best_by_path = {}
        for idx in candidate_indices:
            path = self.chunks[idx].get("relative_path")
            if not path or scores[idx] <= 0:
                continue
            best = best_by_path.get(path)
            if best is None:
                best_by_path[path] = idx
            elif scores[idx] > scores[best]:
                scores[best] *= self._SIBLING_SCORE_FACTOR
                best_by_path[path] = idx
            else:
                scores[idx] *= self._SIBLING_SCORE_FACTOR

    def retrieve(
        self,
        query,
        top_k=10,
        metadata_filter=None,
        allowed_roles=None
    ):

        self._refresh_if_stale()

        query = normalize_codes(query, self._known_codes)
        query_tokens = (
            self._tokenize(query)
        )

        if metadata_filter:
            candidate_indices = [
                idx
                for idx, chunk in enumerate(self.chunks)
                if self._matches_filter(chunk, metadata_filter)
            ]
        else:
            # No filter → every chunk is a candidate; skip the per-chunk scan.
            candidate_indices = range(len(self.chunks))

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
        segments = self._phrase_segments(query)
        has_multiword_segment = any(
            len([w for w in seg if w not in self.STOPWORDS]) >= 2
            for seg in segments
        )

        if has_multiword_segment:
            raw_max = float(scores.max()) if len(scores) else 0.0
            if raw_max > 0.0:
                for idx in candidate_indices:
                    bonus = self._phrase_boost(
                        self._chunk_texts_lower[idx],
                        segments,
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

        abbreviation = requested_abbreviation(query)
        if abbreviation in self._definition_postings:
            scores[self._definition_postings[abbreviation]] += float(scores.max()) + 1.0

        # Keep each source's best passage at full strength. A modest discount
        # on its additional passages lets a comparably relevant second source
        # reach the reranker, while a much stronger sibling still ranks ahead.
        self._discount_sibling_passages(scores, candidate_indices)

        # Never pad candidate pools with 0.0-score chunks: zero-score padding
        # receives non-zero RRF ranks downstream and evicts true dense/entity hits.
        positive_indices = [idx for idx in candidate_indices if scores[idx] > 0.0]

        # nlargest is O(n log k) vs O(n log n) for a full sort, and matches
        # sorted(..., reverse=True)[:k] exactly (including tie order).
        ranked_indices = heapq.nlargest(
            top_k,
            positive_indices,
            key=scores.__getitem__
        )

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

        return results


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
