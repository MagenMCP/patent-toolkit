"""Fixtures for the toolkit tests: no network, storage inside tmp_path, a fresh library database per test, and the
offline guard and configuration singletons reset after every test."""

from __future__ import annotations

import hashlib
import json
import socket as _socket

import pytest
import yaml

from toolkit.common.ids import UUIDStr
from toolkit.rfclib.db import Database


class NetworkBlockedError(RuntimeError):
    """Raised when a test attempts a network operation."""


@pytest.fixture(autouse=True)
def _block_network(monkeypatch):
    """Fail any test that tries to open a non-local socket or resolve a host."""
    real_connect = _socket.socket.connect

    def guarded_connect(self, address):
        if self.family == getattr(_socket, "AF_UNIX", None):
            return real_connect(self, address)
        raise NetworkBlockedError(f"network connect blocked: {address!r}")

    def blocked(*args, **kwargs):
        raise NetworkBlockedError(f"network resolution blocked: {args!r}")

    monkeypatch.setattr(_socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(_socket, "getaddrinfo", blocked)
    monkeypatch.setattr(_socket, "gethostbyname", blocked)
    monkeypatch.setattr(_socket, "create_connection", blocked)


@pytest.fixture
def temp_dir(tmp_path):
    """Per-test temporary directory."""
    return tmp_path


@pytest.fixture(autouse=True)
def _restore_guard_state(_block_network):
    """No test leaks network-guard or offline-switch state to another (torn down BEFORE _block_network's undo)."""
    import os
    from toolkit.common import offline
    from toolkit.common.config import get_config
    was_active = offline.guard_active()
    env_before = os.environ.get("PATROLL_OFFLINE")
    yield
    if offline.guard_active() and not was_active:
        offline.remove_network_guard()
    if env_before is None:
        os.environ.pop("PATROLL_OFFLINE", None)
    else:
        os.environ["PATROLL_OFFLINE"] = env_before
    get_config.cache_clear()


@pytest.fixture(autouse=True)
def _isolate_storage(monkeypatch, tmp_path):
    """Storage inside tmp_path; a per-test ./config/defaults.yaml (read through the relative "config" path)."""
    guard_dir = tmp_path / "_guard"
    (guard_dir / "config").mkdir(parents=True)
    with open(guard_dir / "config" / "defaults.yaml", "w") as f:
        yaml.dump({"storage": {"base_path": str(tmp_path / "data"),
                               "database_path": str(tmp_path / "data" / "patroll.db")},
                   "database": {"journal_mode": "WAL"}}, f)
    monkeypatch.chdir(guard_dir)
    from toolkit.common import config as _config
    _config.get_config.cache_clear()
    yield
    _config.get_config.cache_clear()


@pytest.fixture
def test_config(_isolate_storage):
    from toolkit.common.config import get_config
    return get_config()


# ---- library fixtures ------------------------------------------------------------------------------------------

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture
def db(temp_dir):
    """A fresh library database file per test."""
    database = Database(temp_dir / "test.db")
    yield database
    database.close()


@pytest.fixture
def sample_contest_id():
    return UUIDStr.generate()


@pytest.fixture
def make_source(db):
    def _make(name="Test Source", source_type="manual", credibility=0.5, source_id=None):
        source_id = source_id or UUIDStr.generate()
        db.execute(
            "INSERT INTO sources (source_id, name, source_type, credibility_score) VALUES (?, ?, ?, ?)",
            (str(source_id), name, source_type, credibility),
        )
        return source_id
    return _make


@pytest.fixture
def make_document(db):
    def _make(source_id, identifier, title=None, text=None, contest_id=None,
              publication_date=None, document_id=None):
        document_id = document_id or UUIDStr.generate()
        if text is None:
            text = f"Synthetic fixture text for {identifier}."
        metadata = {"contest_id": str(contest_id)} if contest_id else {}
        db.execute(
            "INSERT INTO documents (document_id, source_id, source_identifier, title, content_text, "
            "publication_date, content_hash, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (str(document_id), str(source_id), identifier, title or identifier, text,
             publication_date, sha256_text(text), json.dumps(metadata)),
        )
        return document_id
    return _make


@pytest.fixture
def make_contest(db):
    """Shim: the toolkit has no contests table. A document carries its contest id in metadata only, so there is
    nothing to insert; the fixture just hands the id back (tests that need contest rows are not ported)."""
    def _make(contest_id=None, **_kw):
        return contest_id or UUIDStr.generate()
    return _make


@pytest.fixture
def make_candidate(db):
    """Shim: simulates a database file written by the retired contest pipeline, which had a `candidates` table that
    refers to library documents. The toolkit schema has no such table, so the fixture creates a minimal one."""
    db.execute("CREATE TABLE IF NOT EXISTS candidates (candidate_id TEXT PRIMARY KEY, contest_id TEXT, "
               "document_id TEXT, source_id TEXT, source_identifier TEXT)")

    def _make(contest_id, document_id, source_id, identifier, title=None, date_classification="unsupported",
              date_evidence=None):
        candidate_id = UUIDStr.generate()
        db.execute("INSERT INTO candidates (candidate_id, contest_id, document_id, source_id, source_identifier) "
                   "VALUES (?, ?, ?, ?, ?)", (str(candidate_id), str(contest_id), str(document_id), str(source_id),
                                              identifier))
        return candidate_id
    return _make
