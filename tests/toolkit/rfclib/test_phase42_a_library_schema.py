"""Phase 4.2 step A: shared library documents, contest_documents, document_availability (schema 21)."""

from __future__ import annotations

import json
import sqlite3

import pytest

from toolkit.rfclib.db import SCHEMA_VERSION, Database, SchemaVersionError
from toolkit.common.ids import UUIDStr

CUTOFF = "2003-06-15"


@pytest.fixture
def lib_doc(db, make_source):
    """A library document (origin 'library', no contest) of an RFC-type source."""
    source_id = make_source("RFC Editor", "rfc", 0.9)
    from toolkit.quoteverify.quotes import sha256_text

    def _make(identifier="RFC 1111", text="alpha beta gamma", availability=None):
        doc_id = UUIDStr.generate()
        db.execute(
            "INSERT INTO documents (document_id, source_id, source_identifier, title, content_text, "
            "content_hash, metadata_json, origin) VALUES (?, ?, ?, ?, ?, ?, ?, 'library')",
            (str(doc_id), str(source_id), identifier, identifier, text, sha256_text(text), "{}"))
        for kind, date_text, ev_text, src in availability or []:
            db.execute("INSERT INTO document_availability (document_id, kind, date_text, evidence_text, source) "
                       "VALUES (?, ?, ?, ?, ?)", (str(doc_id), kind, date_text, ev_text, src))
        return doc_id
    _make.source_id = source_id
    return _make


def test_schema_version_matches_the_code(db):
    assert db.query_one("SELECT MAX(version) AS v FROM schema_version")["v"] == SCHEMA_VERSION


def test_no_index_duplicates_the_document_text(db):
    """idx_documents_fts indexed content_text (a full copy of every RFC, about half of a 1.1 GB database)."""
    names = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "idx_documents_fts" not in names
    for r in db.query("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'documents'"):
        cols = [c["name"] for c in db.query(f"PRAGMA index_info('{r['name']}')")]
        assert "content_text" not in cols and "content_html" not in cols


def test_old_schema_database_is_refused(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT)")
    conn.execute("INSERT INTO schema_version (version) VALUES (20)")
    conn.commit()
    conn.close()
    with pytest.raises(SchemaVersionError):
        Database(path).connect()


class TestSharedRowsAreNotMutatedByContests:
    def test_attach_file_and_mark_no_pdf_refuse_library_documents(self, db, lib_doc):
        from toolkit.rfclib.sourcefiles import SourceFileError, attach_source_file, mark_no_pdf
        doc = lib_doc()
        with pytest.raises(SourceFileError, match="library"):
            attach_source_file(db, doc, "x.pdf")
        with pytest.raises(SourceFileError, match="library"):
            mark_no_pdf(db, doc, "none", "https://example.org/x")
