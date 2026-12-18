"""The library-wide inverted index (RFC series): postings per term, built at import, updated incrementally.

Text indexed per document is exactly what contest BM25 indexes (`"{title} {content_text}"` through
`search.bm25.tokenize`), so a library document scores the same as it would as a contest document. Only the
postings are stored (term id, document number, term frequency) and the document length; document frequency,
N and the average length are computed at query time from them.
"""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Optional

import structlog

from toolkit.rfclib.db import Database
from toolkit.rfclib.tokenizer import TOKENIZER_VERSION, tokenize

logger = structlog.get_logger(__name__)

LIBRARY_NAME = "rfc"
_BATCH = 50_000  # postings per executemany


class LibraryIndexError(RuntimeError):
    """The library index is missing or stale: searching it would give wrong results."""


def indexed_text(title: Optional[str], content_text: Optional[str]) -> str:
    return f"{title or ''} {content_text or ''}"


class LibraryIndexer:
    """Adds, replaces and cleans documents in the index. Writes are part of the caller's transaction."""

    def __init__(self, db: Database):
        self.db = db
        self._terms: Optional[dict[str, int]] = None
        self._next_term = 1
        self.removed = False  # postings of a deleted document may be left behind: finish() cleans them

    def _term_ids(self) -> dict[str, int]:
        if self._terms is None:
            rows = self.db.fetchall("SELECT term, term_id FROM lib_terms")
            self._terms = {r["term"]: r["term_id"] for r in rows}
            self._next_term = (max(self._terms.values()) + 1) if self._terms else 1
        return self._terms

    def index_document(self, document_id: str, title: Optional[str], content_text: Optional[str]) -> None:
        """Index a document, replacing any earlier postings it has."""
        existing = self.db.query_one("SELECT doc_no FROM lib_docs WHERE document_id = ?", (str(document_id),))
        if existing:
            self.db.execute("DELETE FROM lib_postings WHERE doc_no = ?", (existing["doc_no"],))  # full scan: rare
            self.db.execute("DELETE FROM lib_docs WHERE doc_no = ?", (existing["doc_no"],))
        tokens = tokenize(indexed_text(title, content_text))
        counts = Counter(tokens)
        doc_no = self.db.execute("INSERT INTO lib_docs (document_id, length) VALUES (?, ?)",
                                 (str(document_id), len(tokens))).lastrowid
        ids = self._term_ids()
        new_terms = []
        for term in counts:
            if term not in ids:
                ids[term] = self._next_term
                new_terms.append((self._next_term, term))
                self._next_term += 1
        for i in range(0, len(new_terms), _BATCH):
            self.db.executemany("INSERT INTO lib_terms (term_id, term) VALUES (?, ?)", new_terms[i:i + _BATCH])
        rows = [(ids[t], doc_no, tf) for t, tf in counts.items()]
        for i in range(0, len(rows), _BATCH):
            self.db.executemany("INSERT INTO lib_postings (term_id, doc_no, tf) VALUES (?, ?, ?)", rows[i:i + _BATCH])

    def finish(self, mirror_index_sha256: Optional[str] = None, skipped: int = 0,
               root_path: Optional[str] = None) -> None:
        """Remove postings of deleted documents and record the state of the library."""
        with self.db.transaction():
            if self.removed:
                self.db.execute("DELETE FROM lib_postings WHERE doc_no NOT IN (SELECT doc_no FROM lib_docs)")
                self.removed = False
            now = datetime.now(timezone.utc).isoformat()
            docs = self.db.query_one("SELECT COUNT(*) AS n FROM documents WHERE origin = 'library'")["n"]
            indexed = self.db.query_one("SELECT COUNT(*) AS n FROM lib_docs")["n"]
            row = self.db.query_one("SELECT library_id FROM libraries WHERE name = ?", (LIBRARY_NAME,))
            if row is None:
                self.db.execute("INSERT INTO libraries (library_id, name, kind) VALUES (?, ?, 'rfc')",
                                (str(uuid.uuid4()), LIBRARY_NAME))
            self.db.execute(
                "UPDATE libraries SET doc_count = ?, indexed_doc_count = ?, skipped_count = ?, "
                "tokenizer_version = ?, index_updated_at = ?, last_import_at = COALESCE(?, last_import_at), "
                "mirror_index_sha256 = COALESCE(?, mirror_index_sha256), root_path = COALESCE(?, root_path) "
                "WHERE name = ?",
                (docs, indexed, skipped, TOKENIZER_VERSION, now, now if mirror_index_sha256 else None,
                 mirror_index_sha256, root_path, LIBRARY_NAME))


def check_index_current(db: Database) -> bool:
    """True when the library has documents and an index that matches them; False when there is no library.

    Raises LibraryIndexError (fail closed) when documents lack postings or the index was built with another
    tokenizer: the answer would silently differ from contest search.
    """
    docs = db.query_one("SELECT COUNT(*) AS n FROM documents WHERE origin = 'library'")["n"]
    if docs == 0:
        return False
    missing = db.query_one("SELECT COUNT(*) AS n FROM documents d WHERE d.origin = 'library' AND NOT EXISTS "
                           "(SELECT 1 FROM lib_docs l WHERE l.document_id = d.document_id)")["n"]
    if missing:
        raise LibraryIndexError(f"{missing} library document(s) are not in the search index; run "
                                "`reindex_library(db)`")
    lib = db.query_one("SELECT tokenizer_version FROM libraries WHERE name = ?", (LIBRARY_NAME,))
    if lib is None or lib["tokenizer_version"] != TOKENIZER_VERSION:
        raise LibraryIndexError("the library index was built with another tokenizer (or never recorded); run "
                                "`reindex_library(db)`")
    return True


def reindex_library(db: Database) -> int:
    """Rebuild the whole index from the stored texts. Returns the number of documents indexed."""
    indexer = LibraryIndexer(db)
    docs = db.query("SELECT document_id, title, content_text FROM documents WHERE origin = 'library' "
                    "ORDER BY document_id")
    with db.transaction():
        db.execute("DELETE FROM lib_postings")
        db.execute("DELETE FROM lib_docs")
        db.execute("DELETE FROM lib_terms")
    for i in range(0, len(docs), 500):
        with db.transaction():
            for d in docs[i:i + 500]:
                indexer.index_document(d["document_id"], d["title"], d["content_text"])
    indexer.finish()
    return len(docs)
