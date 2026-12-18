"""NEW tests (not ported): replacements for contest-table tests, the read-only open and the in-use check."""

from __future__ import annotations

import sqlite3

import pytest

from toolkit.common.ids import UUIDStr
from toolkit.rfclib.db import SCHEMA_VERSION, Database, SchemaVersionError
from toolkit.rfclib.rfc_import import _in_use


def count(db, table):
    return db.query_one(f"SELECT COUNT(*) AS n FROM {table}")["n"]


def test_constraint_failure_midway_leaves_no_partial_rows(db):
    """Replaces the contests/claims version: the second statement violates a foreign key; the first must not survive."""
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction():
            db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                       (str(UUIDStr.generate()), "S1", "manual"))
            db.execute("INSERT INTO documents (document_id, source_id, source_identifier, content_hash) "
                       "VALUES (?, ?, ?, ?)", (str(UUIDStr.generate()), str(UUIDStr.generate()), "X", "a" * 64))
    assert count(db, "sources") == 0 and count(db, "documents") == 0


def test_a_new_database_has_only_the_library_tables(db):
    names = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"sources", "documents", "document_availability", "libraries", "lib_docs", "lib_terms", "lib_postings",
            "contest_documents", "schema_version"} <= names
    assert not names & {"contests", "claims", "candidates", "evidence", "coverage_matrix", "rankings"}
    assert db.query_one("SELECT MAX(version) AS v FROM schema_version")["v"] == SCHEMA_VERSION == 25


def test_read_only_open_reads_and_never_writes(tmp_path):
    tmp_path = tmp_path / "d"
    tmp_path.mkdir()
    path = tmp_path / "ro.db"
    writer = Database(path)
    writer.execute("INSERT INTO sources (source_id, name, source_type) VALUES ('s1', 'S', 'manual')")
    writer.close()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    ro = Database(path, read_only=True)
    assert count(ro, "sources") == 1
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("INSERT INTO sources (source_id, name, source_type) VALUES ('s2', 'T', 'manual')")
    ro.close()
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before  # no byte changed, no -wal/-shm file


def test_read_only_open_refuses_a_missing_file_and_a_foreign_schema(tmp_path):
    tmp_path = tmp_path / "d"
    tmp_path.mkdir()
    with pytest.raises(FileNotFoundError):
        Database(tmp_path / "nope.db", read_only=True).connect()
    assert not (tmp_path / "nope.db").exists() and list(tmp_path.iterdir()) == []  # nothing was created
    raw = tmp_path / "old.db"
    c = sqlite3.connect(raw)
    c.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT)")
    c.execute("INSERT INTO schema_version (version) VALUES (2)")
    c.commit(); c.close()
    with pytest.raises(SchemaVersionError):
        Database(raw, read_only=True).connect()
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    with pytest.raises(SchemaVersionError):
        Database(empty, read_only=True).connect()  # no schema_version table: fail closed, never create


def test_in_use_is_false_without_the_retired_tables_and_true_for_a_registered_document(db, make_source):
    src = make_source("RFC Editor", "rfc")
    db.execute("INSERT INTO documents (document_id, source_id, source_identifier, content_hash, origin) "
               "VALUES ('d1', ?, 'RFC 1', ?, 'library')", (str(src), "a" * 64))
    assert not _in_use(db, "d1")
    db.execute("INSERT INTO contest_documents (contest_id, document_id) VALUES ('c1', 'd1')")
    assert _in_use(db, "d1") and not _in_use(db, "other")
