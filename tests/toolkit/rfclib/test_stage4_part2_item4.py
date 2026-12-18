"""Stage 4.1 part 2, item 4: keep the original PDF (or source file) of every reference with its SHA-256;
flag references with no obtainable PDF."""

from __future__ import annotations

import hashlib
import json

import pytest

from toolkit.common.config import get_config

PDF_BYTES = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"


@pytest.fixture
def docs_dir():
    d = get_config().storage.docs_dir
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()


@pytest.fixture
def doc(db, sample_contest_id, make_contest, make_source, make_document):
    make_contest(sample_contest_id)
    src = make_source("Manual", "manual", 0.9)
    return make_document(src, "REF-1", "Reference one", text="body", contest_id=sample_contest_id)


def row(db, doc):
    return db.query_one("SELECT * FROM documents WHERE document_id = ?", (str(doc),))


class TestStatusFlags:
    def test_no_file_and_no_marker_is_flagged_fail_closed(self, db, doc):
        from toolkit.rfclib.sourcefiles import source_file_status
        s = source_file_status(db, doc)
        assert s.status == "no_pdf_kept" and s.needs_human_review and "no PDF" in s.flag

    def test_marking_no_pdf_obtainable_needs_a_reason_and_a_link(self, db, doc):
        from toolkit.rfclib.sourcefiles import SourceFileError, mark_no_pdf, source_file_status
        with pytest.raises(SourceFileError):
            mark_no_pdf(db, doc, reason="", link="https://example.org/x")
        with pytest.raises(SourceFileError):
            mark_no_pdf(db, doc, reason="web page only", link="")
        with pytest.raises(SourceFileError):
            mark_no_pdf(db, doc, reason="web page only", link="javascript:alert(1)")
        mark_no_pdf(db, doc, reason="web page only", link="https://example.org/x")
        s = source_file_status(db, doc)
        assert s.status == "no_pdf_obtainable" and s.link == "https://example.org/x"
        assert "link" in s.flag and s.needs_human_review
        meta = json.loads(row(db, doc)["metadata_json"])
        assert meta["contest_id"]  # existing metadata is kept
        assert meta["no_pdf_obtainable"]["reason"] == "web page only"

    def test_attaching_a_pdf_clears_the_no_pdf_marker(self, db, doc, docs_dir):
        from toolkit.rfclib.sourcefiles import attach_source_file, mark_no_pdf, source_file_status
        mark_no_pdf(db, doc, reason="none found", link="https://example.org/x")
        (docs_dir / "ref1.pdf").write_bytes(PDF_BYTES)
        attach_source_file(db, doc, "ref1.pdf")
        assert source_file_status(db, doc).status == "pdf_kept"
        assert "no_pdf_obtainable" not in json.loads(row(db, doc)["metadata_json"])

    def test_a_changed_file_is_flagged(self, db, doc, docs_dir):
        from toolkit.rfclib.sourcefiles import attach_source_file, source_file_status
        (docs_dir / "ref1.pdf").write_bytes(PDF_BYTES)
        attach_source_file(db, doc, "ref1.pdf")
        (docs_dir / "ref1.pdf").write_bytes(PDF_BYTES + b"tampered")
        s = source_file_status(db, doc)
        assert s.status == "kept_file_changed" and s.needs_human_review and "changed" in s.flag

    def test_a_missing_file_is_flagged(self, db, doc, docs_dir):
        from toolkit.rfclib.sourcefiles import attach_source_file, source_file_status
        (docs_dir / "ref1.pdf").write_bytes(PDF_BYTES)
        attach_source_file(db, doc, "ref1.pdf")
        (docs_dir / "ref1.pdf").unlink()
        s = source_file_status(db, doc)
        assert s.status == "kept_file_missing" and s.needs_human_review and "missing" in s.flag

    def test_a_recorded_path_without_a_hash_is_not_trusted(self, db, doc, docs_dir):
        from toolkit.rfclib.sourcefiles import source_file_status
        (docs_dir / "ref1.pdf").write_bytes(PDF_BYTES)
        db.execute("UPDATE documents SET file_path = 'ref1.pdf' WHERE document_id = ?", (str(doc),))
        s = source_file_status(db, doc)
        assert s.status != "pdf_kept" and s.needs_human_review

    def test_a_malformed_hash_is_refused_by_the_database(self, db, doc):
        import sqlite3
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE documents SET source_file_sha256 = 'XYZ' WHERE document_id = ?", (str(doc),))

    def test_an_unreadable_marker_is_not_trusted(self, db, doc):
        from toolkit.rfclib.sourcefiles import source_file_status
        db.execute("UPDATE documents SET metadata_json = ? WHERE document_id = ?",
                   (json.dumps({"no_pdf_obtainable": "yes"}), str(doc)))
        s = source_file_status(db, doc)
        assert s.status == "no_pdf_kept" and s.needs_human_review


