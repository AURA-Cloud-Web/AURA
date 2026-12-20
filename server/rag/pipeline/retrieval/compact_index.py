"""Memory-compact storage for the keyword index on a 512 MB host.

Same data and same arithmetic as rank_bm25 and plain strings, stored as arrays
instead of one Python dict and one Python string per passage.
"""
import ctypes
import gc
from array import array
from bisect import bisect_right
from functools import lru_cache

import numpy as np
from rank_bm25 import BM25Okapi


_WORD_BYTES = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


class CompactBM25Okapi(BM25Okapi):
    """BM25Okapi whose term counts are inverted arrays, not a dict per document.

    Scores are bit-for-bit those of BM25Okapi: a document without the term adds
    exactly 0 there, so only the documents that contain it are computed here.
    """

    def _initialize(self, corpus):
        # nd keeps first-seen order, like the parent, so the idf sum is identical.
        nd, term_ids = {}, {}
        doc_len = array("q")
        terms, docs, counts = array("I"), array("I"), array("I")
        for index, document in enumerate(corpus):
            doc_len.append(len(document))
            frequencies = {}
            for word in document:
                frequencies[word] = frequencies.get(word, 0) + 1
            for word, count in frequencies.items():
                nd[word] = nd.get(word, 0) + 1
                terms.append(term_ids.setdefault(word, len(term_ids)))
                docs.append(index)
                counts.append(count)
        self.corpus_size = len(doc_len)
        self.doc_len = np.array(doc_len, dtype=np.int64)
        self.avgdl = int(self.doc_len.sum()) / self.corpus_size

        order = np.argsort(np.frombuffer(terms, dtype=np.uint32), kind="stable") if terms else []
        self._docs = np.array(docs, dtype=np.uint32)[order]
        counts = np.array(counts, dtype=np.uint32)[order]
        if not len(counts) or counts.max() <= 0xFFFF:
            counts = counts.astype(np.uint16)
        self._counts = counts
        self._term_ids = term_ids
        self._starts = np.concatenate(
            ([0], np.cumsum(np.fromiter(nd.values(), dtype=np.int64, count=len(nd)))))
        self._length_norm = self.k1 * (1 - self.b + self.b * self.doc_len / self.avgdl)
        del self.doc_freqs
        return nd

    def postings(self, term):
        """(document indices, occurrence counts) for one term, in document order."""
        term_id = self._term_ids.get(term)
        if term_id is None:
            return self._docs[:0], self._counts[:0]
        span = slice(self._starts[term_id], self._starts[term_id + 1])
        return self._docs[span], self._counts[span]

    def get_scores(self, query):
        score = np.zeros(self.corpus_size)
        for term in query:
            docs, counts = self.postings(term)
            if len(docs):
                counts = counts.astype(np.int64)
                score[docs] += (self.idf.get(term) or 0) * (
                    counts * (self.k1 + 1) / (counts + self._length_norm[docs]))
        return score

    def get_batch_scores(self, query, doc_ids):
        return self.get_scores(query)[doc_ids].tolist()


class PackedTexts:
    """Append-only list of strings kept as one UTF-8 buffer.

    Python stores a string that contains a single curly quote at 2 bytes per
    character, and one emoji makes it 4. UTF-8 keeps the same text smaller, and
    one buffer can be searched for a word in a single pass.
    """

    # Ends every text, so a word at its edge has a non-word neighbour.
    _SEPARATOR = b"\n"

    def __init__(self, texts=()):
        self._buffer, self._ends = bytearray(), array("Q", [0])
        # Searches repeat the same words, so recent lookups are kept.
        self._find = lru_cache(maxsize=256)(self._scan)
        for text in texts:
            self.append(text)

    def append(self, text):
        self._buffer += text.encode("utf-8", "surrogatepass") + self._SEPARATOR
        self._ends.append(len(self._buffer))
        if self._find.cache_info().currsize:
            self._find.cache_clear()

    def __len__(self):
        return len(self._ends) - 1

    def __getitem__(self, index):
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        return self._buffer[self._ends[index]:self._ends[index + 1] - 1].decode("utf-8", "surrogatepass")

    def _is_word_character(self, position):
        r"""re's \w for the character that the byte at this position belongs to."""
        byte = self._buffer[position]
        if byte < 0x80:
            return byte in _WORD_BYTES
        start = position
        while self._buffer[start] & 0xC0 == 0x80:
            start -= 1
        lead = self._buffer[start]
        size = 2 if lead < 0xE0 else 3 if lead < 0xF0 else 4
        return bytes(self._buffer[start:start + size]).decode("utf-8", "surrogatepass").isalnum()

    def containing(self, text, whole_word=False):
        r"""Indices of the texts that contain this one, in order.

        `whole_word` matches as re's \b does on both sides, for text made of
        [A-Za-z0-9_-]. The text must not contain a newline. The result is
        shared between calls and read-only.
        """
        return self._find(text, whole_word)

    def _scan(self, text, whole_word):
        needle = text.encode("utf-8", "surrogatepass")
        find, ends, size = self._buffer.find, self._ends, len(needle)
        starts_in_word, ends_in_word = needle[0] in _WORD_BYTES, needle[-1] in _WORD_BYTES
        found, index, position = array("I"), 0, find(needle)
        while position >= 0:
            if whole_word and (
                (position > 0 and self._is_word_character(position - 1)) == starts_in_word
                or self._is_word_character(position + size) == ends_in_word
            ):
                position = find(needle, position + 1)
                continue
            index = bisect_right(ends, position, index) - 1
            found.append(index)
            position = find(needle, ends[index + 1])
        result = np.array(found, dtype=np.uint32)
        result.flags.writeable = False
        return result


def release_free_memory():
    """Return memory freed during startup to the system (glibc only; otherwise a no-op)."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass
