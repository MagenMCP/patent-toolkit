"""NEW, opt-in: the real imported library opens read-only and answers. Skipped unless TOOLKIT_REAL_DB points to a
database file, e.g.  TOOLKIT_REAL_DB=data/patroll.db pytest tests/toolkit/rfclib/test_real_library.py
The file is opened with mode=ro&immutable=1: nothing is written and no -wal/-shm file is created."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from toolkit.common.config import get_config
from toolkit.rfclib.db import Database
from toolkit.rfclib.index import check_index_current
from toolkit.rfclib.search import LibrarySearcher
from toolkit.rfclib.tokenizer import BM25Parameters

REAL = str(Path(os.environ["TOOLKIT_REAL_DB"]).resolve()) if os.environ.get("TOOLKIT_REAL_DB") else None  # absolute: the suite changes directory
pytestmark = pytest.mark.skipif(not REAL, reason="set TOOLKIT_REAL_DB to a library database file")


def test_the_real_library_loads_is_indexed_and_searches():
    before = {p.name: p.stat().st_mtime_ns for p in Path(REAL).parent.iterdir()}
    db = Database(Path(REAL), read_only=True)
    try:
        assert db.query_one("SELECT COUNT(*) AS n FROM documents WHERE origin = 'library'")["n"] > 0
        assert check_index_current(db) is True
        out = LibrarySearcher(db, BM25Parameters(), get_config().library).search("session ticket", cutoff=None, limit=3)
        assert out.hits and out.hits[0].score > 0
    finally:
        db.close()
    assert {p.name: p.stat().st_mtime_ns for p in Path(REAL).parent.iterdir()} == before
