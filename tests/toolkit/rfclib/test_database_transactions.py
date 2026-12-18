"""
Unit Tests for database transactions (D3), per-path database cache (D4), and
execute() results (D5).
"""

from __future__ import annotations

import sqlite3

import pytest

from toolkit.rfclib.db import Database, ExecResult, close_database, get_database
from toolkit.common.ids import UUIDStr


def count(db: Database, table: str) -> int:
    return db.query_one(f"SELECT COUNT(*) AS n FROM {table}")["n"]


class TestTransactions:
    """D3: transaction() is a real BEGIN/COMMIT/ROLLBACK."""

    def test_commit_persists_and_is_visible_to_other_connection(self, db, temp_dir):
        other = Database(temp_dir / "test.db")  # second connection to the same file
        other.connect()  # connect first: schema init writes, which would wait on db's write lock
        try:
            with db.transaction():
                db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                           (str(UUIDStr.generate()), "S1", "manual"))
                # Uncommitted work is invisible to another connection
                assert count(other, "sources") == 0
            assert count(other, "sources") == 1
        finally:
            other.close()

    def test_exception_rolls_back_every_step(self, db):
        with pytest.raises(RuntimeError):
            with db.transaction():
                db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                           (str(UUIDStr.generate()), "S1", "manual"))
                db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                           (str(UUIDStr.generate()), "S2", "manual"))
                raise RuntimeError("fail midway")
        assert count(db, "sources") == 0
        assert not db.in_transaction


    def test_statement_inside_transaction_does_not_autocommit(self, db, temp_dir):
        """cursor()/execute() must not commit the surrounding transaction early."""
        with pytest.raises(RuntimeError):
            with db.transaction():
                db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                           (str(UUIDStr.generate()), "S1", "manual"))
                db.fetchall("SELECT * FROM sources")  # a read must not end the transaction either
                raise RuntimeError("after reads and writes")
        assert count(db, "sources") == 0

    def test_nested_inner_failure_rolls_back_only_inner(self, db):
        """Nesting is SAVEPOINT based: the outer block can catch and continue."""
        with db.transaction():
            db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                       (str(UUIDStr.generate()), "outer", "manual"))
            with pytest.raises(RuntimeError):
                with db.transaction():
                    db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                               (str(UUIDStr.generate()), "inner", "manual"))
                    raise RuntimeError("inner fails")
            assert db.in_transaction  # outer still open
        names = {r["name"] for r in db.query("SELECT name FROM sources")}
        assert names == {"outer"}

    def test_nested_inner_success_is_discarded_if_outer_fails(self, db):
        with pytest.raises(RuntimeError):
            with db.transaction():
                with db.transaction():
                    db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                               (str(UUIDStr.generate()), "inner", "manual"))
                raise RuntimeError("outer fails after inner succeeded")
        assert count(db, "sources") == 0


class TestDatabaseCache:
    """D4: get_database caches per resolved path, not one global instance."""

    def test_different_paths_give_different_databases(self, temp_dir):
        a = get_database(temp_dir / "a.db")
        b = get_database(temp_dir / "b.db")
        assert a is not b
        assert a.db_path != b.db_path
        a.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                  (str(UUIDStr.generate()), "only-in-a", "manual"))
        assert count(a, "sources") == 1
        assert count(b, "sources") == 0

    def test_same_path_gives_same_instance(self, temp_dir):
        first = get_database(temp_dir / "x.db")
        again = get_database(temp_dir / "sub" / ".." / "x.db")  # resolves to the same file
        assert first is again

    def test_default_path_follows_configuration(self, test_config):
        db = get_database()
        assert db.db_path == test_config.storage.database_path.resolve()

    def test_close_database_by_path_only_closes_that_one(self, temp_dir):
        a = get_database(temp_dir / "a.db")
        b = get_database(temp_dir / "b.db")
        a.connect()
        b.connect()
        close_database(temp_dir / "a.db")
        assert a._conn is None
        assert b._conn is not None
        assert get_database(temp_dir / "a.db") is not a  # forgotten, so a fresh instance


class TestExecuteResults:
    """D5: execute() returns data, not a closed cursor."""

    def test_insert_reports_rowcount_and_lastrowid(self, db):
        result = db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                            (str(UUIDStr.generate()), "S1", "manual"))
        assert isinstance(result, ExecResult)
        assert result.rowcount == 1
        assert isinstance(result.lastrowid, int) and result.lastrowid > 0

    def test_lastrowid_increases_between_inserts(self, db):
        first = db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                           (str(UUIDStr.generate()), "S1", "manual"))
        second = db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                            (str(UUIDStr.generate()), "S2", "manual"))
        assert second.lastrowid == first.lastrowid + 1

    def test_update_and_delete_rowcount(self, db):
        for name in ("S1", "S2", "S3"):
            db.execute("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)",
                       (str(UUIDStr.generate()), name, "manual"))
        updated = db.execute("UPDATE sources SET enabled = 0 WHERE name IN (?, ?)", ("S1", "S2"))
        assert updated.rowcount == 2
        assert db.execute("UPDATE sources SET enabled = 0 WHERE name = ?", ("missing",)).rowcount == 0
        assert db.execute("DELETE FROM sources WHERE enabled = 0").rowcount == 2

    def test_executemany_rowcount(self, db):
        rows = [(str(UUIDStr.generate()), f"S{i}", "manual") for i in range(4)]
        result = db.executemany("INSERT INTO sources (source_id, name, source_type) VALUES (?, ?, ?)", rows)
        assert result.rowcount == 4
        assert count(db, "sources") == 4

    def test_result_is_usable_after_return(self, db):
        """Nothing about the result depends on an open cursor."""
        result = db.execute("SELECT 1")
        assert result.rowcount == -1  # SQLite reports -1 for SELECT
        assert result._fields == ("rowcount", "lastrowid")  # plain data, no cursor attached
