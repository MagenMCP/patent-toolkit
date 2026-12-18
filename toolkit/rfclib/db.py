"""SQLite layer for the library: documents, sources, availability evidence and the library-wide index.

The schema is the library part of the PATROLL schema, table for table and column for column, and SCHEMA_VERSION
stays 25, so an existing data/patroll.db (the imported RFC library) opens unchanged. Tables of the dropped
contest pipeline (contests, candidates, ...) are not created for a new file; if an existing file has them they are
left alone, and an import still refuses to replace a document that one of them refers to.

Transactions: autocommit connection; transaction() issues BEGIN IMMEDIATE / COMMIT, nested use is a SAVEPOINT.
Parameterized queries only. A Database instance is bound to one connection and is not thread-safe.
"""

from __future__ import annotations

import sqlite3
import logging
from pathlib import Path
from typing import Any, Iterator, NamedTuple, Optional
from contextlib import contextmanager

from toolkit.common.config import get_config, DatabaseConfig

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 25

SCHEMA_SQL = """
-- Research sources registry
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    source_type TEXT NOT NULL CHECK (source_type IN
        ('rfc', 'patent', 'github', 'arxiv', 'archive', 'manual', 'crossref', 'semantic_scholar')),
    base_url TEXT,
    rate_limit_config_json TEXT,  -- JSON object
    enabled BOOLEAN NOT NULL DEFAULT 1,
    credibility_score REAL DEFAULT 0.5,
    last_accessed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Documents (cached full-text)
CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(source_id),
    source_identifier TEXT NOT NULL,  -- RFC number, patent number, DOI, etc.
    title TEXT,
    authors_json TEXT,  -- JSON array
    publication_date TEXT CHECK (publication_date IS NULL OR date(publication_date) IS publication_date),  -- calendar date YYYY-MM-DD
    filing_date TEXT CHECK (filing_date IS NULL OR date(filing_date) IS filing_date),  -- calendar date YYYY-MM-DD
    priority_date TEXT CHECK (priority_date IS NULL OR date(priority_date) IS priority_date),  -- calendar date YYYY-MM-DD
    repository_commit_date TEXT CHECK (repository_commit_date IS NULL OR date(repository_commit_date) IS repository_commit_date),  -- calendar date YYYY-MM-DD
    release_date TEXT CHECK (release_date IS NULL OR date(release_date) IS release_date),  -- calendar date YYYY-MM-DD
    archive_capture_date TEXT CHECK (archive_capture_date IS NULL OR date(archive_capture_date) IS archive_capture_date),  -- calendar date YYYY-MM-DD
    content_hash TEXT NOT NULL,  -- SHA256 of raw content
    content_text TEXT,  -- Extracted plain text
    content_html TEXT,  -- Original HTML if applicable
    file_path TEXT,  -- Local file path
    file_size_bytes INTEGER,
    mime_type TEXT,
    -- SHA-256 of the original file's bytes (the kept PDF/source file); content_hash is of the extracted text
    -- page number -> char range of content_text, fingerprinted with the text (pagemap.py)
    page_map_json TEXT CHECK (page_map_json IS NULL OR json_valid(page_map_json)),
    source_file_sha256 TEXT CHECK (source_file_sha256 IS NULL
        OR (length(source_file_sha256) = 64 AND source_file_sha256 NOT GLOB '*[^0-9a-f]*')),
    metadata_json TEXT CHECK (metadata_json IS NULL OR json_valid(metadata_json)),  -- JSON object for source-specific metadata
    -- Contest membership and role are real (generated) columns: queries join on them, never LIKE over JSON.
    contest_id TEXT GENERATED ALWAYS AS (json_extract(metadata_json, '$.contest_id')) VIRTUAL,
    role TEXT GENERATED ALWAYS AS (COALESCE(json_extract(metadata_json, '$.role'), '')) VIRTUAL,
    -- 'contest': belongs to one contest (metadata contest_id; target patent, hand-entered references).
    -- 'library': shared by every contest (e.g. the RFC series); never has a contest_id; a contest uses it
    -- through contest_documents and its own candidate.
    origin TEXT NOT NULL DEFAULT 'contest' CHECK (origin IN ('contest', 'library')),
    -- Library documents: the shared submission PDF (file under the documents directory, SHA-256 of its bytes),
    -- recorded by `attach_library_pdf` after the PDF's text was checked to be this RFC.
    pdf_path TEXT,
    pdf_sha256 TEXT CHECK (pdf_sha256 IS NULL OR (length(pdf_sha256) = 64 AND pdf_sha256 NOT GLOB '*[^0-9a-f]*')),
    downloaded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),  -- Document.retrieved_at
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (origin = 'contest' OR contest_id IS NULL),
    CHECK ((pdf_path IS NULL) = (pdf_sha256 IS NULL))
);

-- A document is unique per contest: two contests on the same target patent (or the same RFC) each get
-- their own row. Documents without a contest stay unique per source/identifier/content.
CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_unique_per_contest
    ON documents(source_id, source_identifier, content_hash, COALESCE(contest_id, ''));
CREATE INDEX IF NOT EXISTS idx_documents_source ON documents(source_id);
CREATE INDEX IF NOT EXISTS idx_documents_contest ON documents(contest_id);
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(content_hash);
CREATE INDEX IF NOT EXISTS idx_documents_pub_date ON documents(publication_date);
-- (no index on content_text: it would store a second copy of every document's text)

-- A consumer's registered use of a shared library document (no copies). Kept so that a re-import never replaces or
-- re-types a document somebody uses. contest_id is an opaque id here: the contests table of the retired pipeline is
-- not part of the toolkit schema, so there is no foreign key to it (an older file that has one is unaffected).
CREATE TABLE IF NOT EXISTS contest_documents (
    contest_id TEXT NOT NULL,
    document_id TEXT NOT NULL REFERENCES documents(document_id),
    role TEXT NOT NULL DEFAULT 'prior_art' CHECK (role IN ('prior_art', 'known_reference', 'target_patent')),
    added_via TEXT NOT NULL DEFAULT 'manual' CHECK (added_via IN ('manual', 'search_hit')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (contest_id, document_id)
);
CREATE INDEX IF NOT EXISTS idx_contest_documents_document ON contest_documents(document_id);

-- Only shared (library) documents are registered; a contest's own documents carry their contest in metadata.
CREATE TRIGGER IF NOT EXISTS trg_contest_documents_library_only
BEFORE INSERT ON contest_documents
WHEN COALESCE((SELECT origin FROM documents WHERE document_id = NEW.document_id), '') != 'library'
BEGIN
    SELECT RAISE(ABORT, 'only library documents can be registered in contest_documents');
END;

-- A library document's origin cannot change once a contest uses it.
CREATE TRIGGER IF NOT EXISTS trg_documents_origin_fixed
BEFORE UPDATE OF origin ON documents
WHEN NEW.origin != OLD.origin AND EXISTS (SELECT 1 FROM contest_documents WHERE document_id = OLD.document_id)
BEGIN
    SELECT RAISE(ABORT, 'a registered library document cannot change origin');
END;

-- Public-availability evidence of a shared document, recorded once (not per contest). Hand-entered
-- evidence for one contest stays in that contest's own document metadata.
CREATE TABLE IF NOT EXISTS document_availability (
    availability_id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('publication_record', 'archive_capture', 'catalog_record', 'citation_by_dated_work')),
    date_text TEXT NOT NULL,  -- as the source gives it: YYYY, YYYY-MM or YYYY-MM-DD (precision is kept)
    evidence_text TEXT NOT NULL,
    source TEXT NOT NULL,  -- e.g. 'RFC Editor index'
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE(document_id, kind, source)
);
CREATE INDEX IF NOT EXISTS idx_document_availability_doc ON document_availability(document_id);

-- Shared libraries (the RFC series): one row per library, written by the import.
CREATE TABLE IF NOT EXISTS libraries (
    library_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('rfc')),
    mirror_index_sha256 TEXT,  -- SHA-256 of the rfc-index.xml of the last import
    root_path TEXT,  -- the mirror directory of the last import: the kept text files are checked there
    doc_count INTEGER NOT NULL DEFAULT 0,  -- library documents
    skipped_count INTEGER NOT NULL DEFAULT 0,  -- files/entries skipped in the last import
    last_import_at TEXT,
    tokenizer_version TEXT,  -- the tokenizer the postings were built with; another one makes the index stale
    indexed_doc_count INTEGER NOT NULL DEFAULT 0,  -- documents with postings
    index_updated_at TEXT
);

-- Library-wide inverted index (same tokenizer as contest search): built at import, updated incrementally.
-- Integer ids keep it small (about 10 bytes a posting).
CREATE TABLE IF NOT EXISTS lib_docs (
    doc_no INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused
    document_id TEXT NOT NULL UNIQUE REFERENCES documents(document_id) ON DELETE CASCADE,
    length INTEGER NOT NULL CHECK (length >= 0)  -- tokens of "title text": the BM25 document length
);
CREATE TABLE IF NOT EXISTS lib_terms (
    term_id INTEGER PRIMARY KEY,
    term TEXT NOT NULL UNIQUE
);
-- Postings of removed documents are deleted by the import (orphans are cleaned there).
CREATE TABLE IF NOT EXISTS lib_postings (
    term_id INTEGER NOT NULL,
    doc_no INTEGER NOT NULL,
    tf INTEGER NOT NULL CHECK (tf > 0),
    PRIMARY KEY (term_id, doc_no)
) WITHOUT ROWID;

-- Schema version
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
"""


class SchemaVersionError(RuntimeError):
    """The database file was created by a different schema version."""


class TransactionError(RuntimeError):
    """Raised on misuse of the transaction API."""


class ExecResult(NamedTuple):
    """What a write statement reports: rows affected and the last inserted rowid."""

    rowcount: int
    lastrowid: Optional[int]


class Database:
    """SQLite database connection manager.

    Transaction model (explicit, documented):
    - The connection runs in autocommit mode (``isolation_level=None``), so a single
      statement outside ``transaction()`` is atomic and immediately durable.
    - ``transaction()`` issues a real ``BEGIN IMMEDIATE`` ... ``COMMIT`` / ``ROLLBACK``.
      Every statement executed inside it, including ones run through ``execute()``,
      ``fetchone()`` etc., belongs to that transaction.
    - Nesting is supported with SAVEPOINTs: an inner ``transaction()`` that raises rolls
      back only its own work and re-raises; the outer block decides whether to continue.
      Work of an inner block that succeeded is still discarded if the outer block fails.
    - A Database instance is bound to one connection and is not thread-safe.
    """
    
    def __init__(self, db_path: Optional[Path] = None, config: Optional[DatabaseConfig] = None,
                 read_only: bool = False):
        """read_only=True opens an EXISTING file without ever writing to it (no directory creation, no pragmas,
        no schema creation, no WAL/SHM files: `mode=ro&immutable=1`); the schema version is still checked."""
        self.config = config or get_config().database
        self.db_path = db_path or get_config().storage.database_path
        self.read_only = read_only
        if not read_only:
            self._ensure_parent_dir()
        self._conn: Optional[sqlite3.Connection] = None
        self._tx_depth = 0
    
    def _ensure_parent_dir(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
    
    def connect(self) -> sqlite3.Connection:
        """Get or create database connection with WAL mode."""
        if self._conn is None:
            if self.read_only:
                if not Path(self.db_path).is_file():
                    raise FileNotFoundError(f"database not found (read-only open): {self.db_path}")
                self._conn = sqlite3.connect(f"file:{Path(self.db_path).resolve()}?mode=ro&immutable=1", uri=True,
                                             isolation_level=None)
            else:
                self._conn = sqlite3.connect(
                    self.db_path,
                    timeout=self.config.busy_timeout / 1000,
                    isolation_level=None,  # Autocommit; transaction() issues explicit BEGIN/COMMIT
                )
            self._conn.row_factory = sqlite3.Row
            try:
                if self.read_only:
                    self._require_schema_version(self._conn)
                else:
                    self._apply_pragmas()
                    self._init_schema()
            except Exception:
                self._conn.close()
                self._conn = None
                raise
        return self._conn
    
    def _apply_pragmas(self) -> None:
        conn = self.connect()
        conn.execute(f"PRAGMA journal_mode = {self.config.journal_mode};")
        conn.execute(f"PRAGMA synchronous = {self.config.synchronous};")
        conn.execute(f"PRAGMA cache_size = {self.config.cache_size};")
        conn.execute(f"PRAGMA busy_timeout = {self.config.busy_timeout};")
        conn.execute("PRAGMA foreign_keys = ON;")
    
    def _check_schema_version(self, conn: sqlite3.Connection) -> None:
        """Refuse a database from another schema version.

        There is no migration code (no real data exists): delete the file and
        let it be recreated. Without this check `CREATE TABLE IF NOT EXISTS`
        would silently keep the old tables.
        """
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
        ).fetchone()
        if not has_table:
            return
        row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
        found = row[0]
        if found is not None and found != SCHEMA_VERSION:
            raise SchemaVersionError(
                f"database {self.db_path} has schema version {found}, this code needs "
                f"{SCHEMA_VERSION}; there is no migration, delete the file to recreate it"
            )

    def _require_schema_version(self, conn: sqlite3.Connection) -> None:
        """Read-only open: the file must already carry this schema version (fail closed, never create)."""
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'").fetchone()
        found = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] if has_table else None
        if found != SCHEMA_VERSION:
            raise SchemaVersionError(f"database {self.db_path} has schema version {found}, this code needs "
                                     f"{SCHEMA_VERSION} (read-only open: nothing was changed)")

    def _init_schema(self) -> None:
        conn = self.connect()
        self._check_schema_version(conn)
        conn.executescript(SCHEMA_SQL)
        # Ensure schema version
        conn.execute(
            "INSERT OR IGNORE INTO schema_version (version) VALUES (?);",
            (SCHEMA_VERSION,)
        )
    
    def close(self) -> None:
        if self._conn:
            self._conn.close()  # an open transaction is rolled back by SQLite
            self._conn = None
        self._tx_depth = 0

    @property
    def in_transaction(self) -> bool:
        return self._tx_depth > 0
    
    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run a block atomically. Outermost use is BEGIN/COMMIT, nested use is a SAVEPOINT."""
        conn = self.connect()
        savepoint = None if self._tx_depth == 0 else f"toolkit_sp_{self._tx_depth}"
        conn.execute("BEGIN IMMEDIATE" if savepoint is None else f"SAVEPOINT {savepoint}")
        self._tx_depth += 1
        try:
            yield conn
        except BaseException:
            self._tx_depth -= 1
            self._rollback(conn, savepoint)
            raise
        else:
            self._tx_depth -= 1
            try:
                conn.execute("COMMIT" if savepoint is None else f"RELEASE {savepoint}")
            except BaseException:
                self._rollback(conn, savepoint)
                raise

    @staticmethod
    def _rollback(conn: sqlite3.Connection, savepoint: Optional[str]) -> None:
        if savepoint is None:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        else:
            conn.execute(f"ROLLBACK TO {savepoint}")
            conn.execute(f"RELEASE {savepoint}")
    
    @contextmanager
    def cursor(self) -> Iterator[sqlite3.Cursor]:
        """Cursor that is closed on exit. It never commits or rolls back: use transaction()."""
        conn = self.connect()
        cursor = conn.cursor()
        try:
            yield cursor
        finally:
            cursor.close()
    
    def execute(self, sql: str, params: tuple = ()) -> ExecResult:
        """Execute one statement; returns rowcount and lastrowid (the cursor itself is closed)."""
        with self.cursor() as cur:
            cur.execute(sql, params)
            return ExecResult(cur.rowcount, cur.lastrowid)
    
    def executemany(self, sql: str, params_list: list[tuple]) -> ExecResult:
        """Execute a statement for many parameter tuples; rowcount is the total rows affected."""
        with self.cursor() as cur:
            cur.executemany(sql, params_list)
            return ExecResult(cur.rowcount, cur.lastrowid)
    
    def fetchone(self, sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
        with self.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()
    
    def fetchall(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    
    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        """Execute query and return list of dicts."""
        rows = self.fetchall(sql, params)
        return [dict(row) for row in rows] if rows else []
    
    def query_one(self, sql: str, params: tuple = ()) -> Optional[dict[str, Any]]:
        row = self.fetchone(sql, params)
        return dict(row) if row else None


# Databases are cached per resolved file path, never one global instance.
_instances: dict[Path, Database] = {}


def _resolve_db_path(db_path: Optional[Path] = None) -> Path:
    return Path(db_path or get_config().storage.database_path).expanduser().resolve()


def get_database(db_path: Optional[Path] = None) -> Database:
    """Get the Database for a path (default: the configured database path).

    The same resolved path returns the same instance; different paths return
    different instances.
    """
    path = _resolve_db_path(db_path)
    db = _instances.get(path)
    if db is None:
        db = Database(path)
        _instances[path] = db
    return db


def close_database(db_path: Optional[Path] = None) -> None:
    """Close and forget one database (by path), or all of them when no path is given."""
    if db_path is not None:
        db = _instances.pop(_resolve_db_path(db_path), None)
        if db:
            db.close()
        return
    for db in list(_instances.values()):
        db.close()
    _instances.clear()


@contextmanager
def database_session(db_path: Optional[Path] = None) -> Iterator[Database]:
    """Context manager yielding the Database for a path; the connection stays cached."""
    yield get_database(db_path)
