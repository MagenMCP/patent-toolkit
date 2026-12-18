"""Schema version checks. Moved from tests/unit/test_schema_v3.py."""

from __future__ import annotations

import sqlite3

import pytest

from toolkit.rfclib.db import SCHEMA_VERSION, Database, SchemaVersionError


def test_schema_version_is_current():
    assert SCHEMA_VERSION == 25


class TestVersionGuard:
    def test_old_schema_is_refused_not_silently_kept(self, tmp_path):
        path = tmp_path / "old.db"
        raw = sqlite3.connect(path)
        raw.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT)")
        raw.execute("INSERT INTO schema_version (version) VALUES (2)")
        raw.commit()
        raw.close()
        with pytest.raises(SchemaVersionError, match="schema version 2"):
            Database(path).connect()

    def test_current_schema_reopens(self, tmp_path):
        path = tmp_path / "new.db"
        Database(path).connect().close()
        Database(path).connect().close()
