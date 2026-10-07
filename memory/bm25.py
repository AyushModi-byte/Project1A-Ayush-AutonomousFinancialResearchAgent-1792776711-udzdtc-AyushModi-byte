"""A small BM25 ranker for the keyword fallback (Blueprint §6 T06 fallback 2).

When the vector route returns nothing - an embedder that cannot load, a query whose words are not in
the embedding model's vocabulary of the topic, a filter that left no vector candidates - the stored
text is still searchable by its words. BM25 (Robertson & Zaragoza, 2009; ``k1=1.5``, ``b=0.75``) is
the standard lexical ranker; it is implemented here, about thirty lines, rather than adding a
dependency for it.
"""

from __future__ import annotations

import math
import re
from collections import Counter

__all__ = ["Bm25Index", "tokenize"]

_WORD = re.compile(r"\$?[a-z0-9][a-z0-9.%$-]*")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "what",
        "which",
        "who",
        "will",
        "with",
    ]
)


def tokenize(text: str) -> list[str]:
    """Lower-case word tokens without stop words; numbers and ``$``/``%`` figures are kept whole."""
    return [t.strip(".-") for t in _WORD.findall(text.lower()) if t.strip(".-") not in _STOP]


class Bm25Index:
    """BM25 over a fixed list of documents.

    Args:
        documents: The texts to rank.
        k1: Term-frequency saturation.
        b: Length normalisation.
    """

    def __init__(self, documents: list[str], *, k1: float = 1.5, b: float = 0.75) -> None:
        self._k1, self._b = k1, b
        self._tokens = [tokenize(d) for d in documents]
        self._lengths = [len(t) for t in self._tokens]
        self._avg = (sum(self._lengths) / len(self._lengths)) if self._lengths else 0.0
        self._tf = [Counter(t) for t in self._tokens]
        df: Counter[str] = Counter()
        for counts in self._tf:
            df.update(counts.keys())
        n = len(documents)
        self._idf = {
            term: math.log(1.0 + (n - freq + 0.5) / (freq + 0.5)) for term, freq in df.items()
        }

    def scores(self, query: str) -> list[float]:
        """Return a BM25 score per document, in the order the documents were given."""
        terms = tokenize(query)
        out: list[float] = []
        for counts, length in zip(self._tf, self._lengths, strict=True):
            total = 0.0
            for term in terms:
                tf = counts.get(term, 0)
                if tf == 0:
                    continue
                norm = 1.0 - self._b + self._b * (length / self._avg if self._avg else 1.0)
                total += self._idf[term] * tf * (self._k1 + 1.0) / (tf + self._k1 * norm)
            out.append(total)
        return out
