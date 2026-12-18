"""The single tokenizer (documents and queries), snippets, and the BM25 scoring parameters / IDF used by the library.

TOKENIZER_VERSION is stored with the library index: changing the tokenizer without changing it is a bug, changing
both makes an existing index stale (reindex). The value is kept as it was so an existing index stays current."""

from __future__ import annotations

import math
import string

from pydantic import BaseModel, ConfigDict
from rank_bm25 import BM25Okapi


class BM25Parameters(BaseModel):
    """Scoring parameters only."""
    model_config = ConfigDict(extra="forbid")

    k1: float = 1.2
    b: float = 0.75
    epsilon: float = 0.25


class LuceneBM25(BM25Okapi):
    """BM25 with a non-negative IDF.

    rank_bm25's Okapi IDF is ln((N - n + 0.5) / (n + 0.5)), which is zero or negative
    for any term present in half or more of the documents, so in a small, curated
    corpus the key terms would score <= 0. This class uses the Lucene/BM25+ form

        idf(t) = ln(1 + (N - n + 0.5) / (n + 0.5))

    with N = number of documents and n = documents containing t. It is strictly
    positive for every term that occurs in at least one document.
    """

    def _calc_idf(self, nd: dict[str, int]) -> None:
        total = 0.0
        for word, n in nd.items():
            idf = math.log(1.0 + (self.corpus_size - n + 0.5) / (n + 0.5))
            self.idf[word] = idf
            total += idf
        self.average_idf = total / len(self.idf) if self.idf else 0.0


# Punctuation stripped from both ends of a token ("key," "(gateway)" "frame."); internal
# characters stay, so "Diffie-Hellman" and "802.15.4" are single tokens.
_EDGE_PUNCTUATION = string.punctuation + "\u2018\u2019\u201c\u201d\u2013\u2014\u2026"


# LEGACY IDENTIFIER, DO NOT CHANGE. The library index stores the id of the tokenizer that built it, and an index
# whose stored id differs from this one is reported stale (check_index_current refuses to search it). The id is
# "patroll-tokenize-v1" because existing databases (data/patroll.db) were indexed under that name; renaming it,
# even cosmetically, makes every existing index stale and forces a full reindex. A real change of the tokenizer
# needs a NEW id on purpose (and then a reindex), never an edit of this constant.
LEGACY_TOKENIZER_ID = "patroll-tokenize-v1"
TOKENIZER_VERSION = LEGACY_TOKENIZER_ID


def tokenize(text: str) -> list[str]:
    """The single tokenizer for documents and queries: lower case, whitespace-split, edge
    punctuation stripped, tokens that were only punctuation dropped."""
    return [t for t in (w.strip(_EDGE_PUNCTUATION) for w in text.lower().split()) if t]


def make_snippet(text: str, query_tokens: list[str], window: int = 200) -> str:
    """Context snippet around the first matched term (shared by contest and library search)."""
    text_lower = text.lower()
    best_pos = len(text)
    for token in query_tokens:
        pos = text_lower.find(token)
        if pos != -1 and pos < best_pos:
            best_pos = pos
    if best_pos == len(text):
        return text[:window] + "..."
    start = max(0, best_pos - window // 2)
    end = min(len(text), start + window)
    snippet = text[start:end]
    if start > 0:
        snippet = "..." + snippet
    if end < len(text):
        snippet = snippet + "..."
    return snippet
