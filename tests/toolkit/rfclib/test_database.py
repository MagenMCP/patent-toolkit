"""
Unit Tests for Database
"""

from __future__ import annotations

import pytest
from toolkit.rfclib.db import Database, SCHEMA_VERSION
from toolkit.common.ids import UUIDStr


class TestDatabase:
    """Test database operations."""
    
    
    def test_schema_version(self, db):
        """Test schema version is recorded."""
        row = db.query_one("SELECT version FROM schema_version WHERE version = ?", (SCHEMA_VERSION,))
        assert row is not None
        assert row["version"] == SCHEMA_VERSION
    
    
    def test_foreign_keys(self, db, make_source, make_document):
        """Test foreign key constraints."""
        # Enable FK
        db.execute("PRAGMA foreign_keys = ON;")
        
        # Insert source and a document with valid source
        source_id = make_source("Test Source", "manual")
        make_document(source_id, "TEST-001")
        
        # Try insert with invalid source - should fail
        with pytest.raises(Exception):
            db.execute(
                "INSERT INTO documents (document_id, source_id, source_identifier, content_hash) VALUES (?, ?, ?, ?)",
                (UUIDStr.generate(), UUIDStr.generate(), "TEST-002", "b" * 64)
            )
    
    def test_wal_mode(self, db):
        """Test WAL mode is enabled."""
        row = db.query_one("PRAGMA journal_mode;")
        assert row["journal_mode"].upper() == "WAL"
