"""Normalize English word forms consistently at indexing and scoring time."""
from functools import lru_cache

from snowballstemmer import EnglishStemmer


_IRREGULAR = {"alumna": "alumni", "alumnus": "alumni", "alumnae": "alumni", "kept": "keep", "per": "each"}


@lru_cache(maxsize=8192)
def word_root(word):
    # Snowball's stemmer is mutable. A cache miss owns its stemmer, so
    # simultaneous requests cannot corrupt one another's tokens.
    word = _IRREGULAR.get(word, word)
    return EnglishStemmer().stemWord(word) if word.isalpha() and len(word) > 3 else word
