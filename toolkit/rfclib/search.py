"""Search the library-wide inverted index. BM25 scoring identical to contest search.

The formula is `LuceneBM25.get_scores` of search/bm25.py written over postings: idf(t) = ln(1 + (N - n + 0.5) /
(n + 0.5)) with N the library's documents and n those containing t, and per query token (a repeated token counts
again, as in contest search) idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len / avgdl)). Query tokens come from
the same tokenizer, so terminology expansion applied to the query text behaves exactly as for contest documents.
A document is a hit when it contains at least one query term.

Library documents that cannot be prior art for the contest (every public-availability date wholly on or after the
cutoff) are left out before ranking and counted; a document with no usable date is kept (fail closed).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

import structlog

from toolkit.common.config import LibraryConfig
from toolkit.rfclib.db import Database
from toolkit.rfclib.index import check_index_current
from toolkit.rfclib.tokenizer import tokenize
from toolkit.rfclib.tokenizer import BM25Parameters
from toolkit.rfclib.dates import earliest_possible_date, parse_partial_date

logger = structlog.get_logger(__name__)

_CHUNK = 500


@dataclass
class LibraryHit:
    document_id: str
    source_id: str
    source_identifier: str
    title: str
    publication_date: Optional[str]
    content_text: str
    score: float  # raw BM25, as LuceneBM25 would give it


@dataclass
class LibrarySearchOutcome:
    hits: list[LibraryHit] = field(default_factory=list)
    candidates: int = 0  # library documents containing a query term, after the cutoff filter
    excluded_after_cutoff: int = 0
    library_documents: int = 0


class LibrarySearcher:
    def __init__(self, db: Database, params: BM25Parameters, config: LibraryConfig):
        self.db = db
        self.params = params
        self.config = config

    def search(self, query_text: str, *, cutoff: Optional[date], limit: int) -> LibrarySearchOutcome:
        out = LibrarySearchOutcome()
        if not check_index_current(self.db):  # raises when stale; False when there is no library
            return out
        stats = self.db.query_one("SELECT COUNT(*) AS n, COALESCE(SUM(length), 0) AS total FROM lib_docs")
        n_docs, total_len = stats["n"], stats["total"]
        out.library_documents = n_docs
        tokens = tokenize(query_text)
        if not tokens or n_docs == 0:
            return out
        avgdl = total_len / n_docs
        k1, b = self.params.k1, self.params.b

        distinct = list(dict.fromkeys(tokens))
        term_ids: dict[str, int] = {}
        for i in range(0, len(distinct), _CHUNK):
            part = distinct[i:i + _CHUNK]
            rows = self.db.fetchall(f"SELECT term, term_id FROM lib_terms WHERE term IN ({','.join('?' * len(part))})",
                                    tuple(part))
            term_ids.update({r["term"]: r["term_id"] for r in rows})
        postings: dict[str, list[tuple[int, int, int]]] = {}
        idf: dict[str, float] = {}
        for term, term_id in term_ids.items():
            rows = self.db.fetchall("SELECT p.doc_no, p.tf, d.length FROM lib_postings p "
                                    "JOIN lib_docs d ON d.doc_no = p.doc_no WHERE p.term_id = ?", (term_id,))
            postings[term] = [(r["doc_no"], r["tf"], r["length"]) for r in rows]
            n = len(rows)
            idf[term] = math.log(1.0 + (n_docs - n + 0.5) / (n + 0.5))

        scores: dict[int, float] = {}
        for term in tokens:  # every occurrence counts, in query order, like rank_bm25
            if term not in postings:
                continue
            weight = idf[term]
            for doc_no, tf, length in postings[term]:
                scores[doc_no] = scores.get(doc_no, 0.0) + weight * (tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / avgdl)))

        # identifiers (for the tie-break and for the cutoff filter)
        info: dict[int, tuple[str, str]] = {}
        doc_nos = list(scores)
        for i in range(0, len(doc_nos), _CHUNK):
            part = doc_nos[i:i + _CHUNK]
            rows = self.db.fetchall(
                f"SELECT l.doc_no, d.document_id, d.source_identifier FROM lib_docs l JOIN documents d "
                f"ON d.document_id = l.document_id WHERE l.doc_no IN ({','.join('?' * len(part))})", tuple(part))
            info.update({r["doc_no"]: (r["document_id"], r["source_identifier"]) for r in rows})

        if cutoff is not None and self.config.exclude_after_cutoff:
            after = self._wholly_after(cutoff, {info[n][0] for n in doc_nos if n in info})
            kept = [n for n in doc_nos if n in info and info[n][0] not in after]
            out.excluded_after_cutoff = len(doc_nos) - len(kept)
            doc_nos = kept
        elif cutoff is None:
            logger.info("library search without a cutoff: no document is excluded by date")
        out.candidates = len(doc_nos)

        ranked = sorted(doc_nos, key=lambda n: (-scores[n], info[n][1]))[:limit]
        for n in ranked:
            row = self.db.query_one("SELECT document_id, source_id, source_identifier, title, publication_date, "
                                    "content_text FROM documents WHERE document_id = ?", (info[n][0],))
            out.hits.append(LibraryHit(
                document_id=row["document_id"], source_id=row["source_id"], source_identifier=row["source_identifier"],
                title=row["title"] or "Untitled", publication_date=row["publication_date"],
                content_text=row["content_text"] or "", score=scores[n]))
        return out

    def _wholly_after(self, cutoff: date, document_ids: set[str]) -> set[str]:
        """Documents with availability dates, all of whose earliest possible dates are on or after the cutoff."""
        earliest: dict[str, Optional[date]] = {}
        unreadable: set[str] = set()
        for r in self.db.fetchall("SELECT document_id, date_text FROM document_availability"):
            if r["document_id"] not in document_ids:
                continue
            parsed = parse_partial_date(r["date_text"])
            if parsed is None:
                unreadable.add(r["document_id"])
                continue
            e = earliest_possible_date(parsed.value, parsed.precision)
            cur = earliest.get(r["document_id"])
            earliest[r["document_id"]] = e if cur is None or e < cur else cur
        return {d for d, e in earliest.items() if e is not None and e >= cutoff and d not in unreadable}
