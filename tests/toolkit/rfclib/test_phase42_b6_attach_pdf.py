"""Shared submission PDF slot on library documents: `attach_library_pdf(db, <rfc-number>, <path>)`."""

from __future__ import annotations

import hashlib

import pytest
from typer.testing import CliRunner

from toolkit.common.config import get_config
from toolkit.rfclib.pdf import LibraryPdfError, attach_library_pdf
from toolkit.rfclib.sourcefiles import (
    FILE_CHANGED, FILE_KEPT_NOT_PDF, FILE_MISSING, PDF_KEPT, SourceFileError, source_file_status)
from tests.toolkit.pdf_fixtures import make_pdf
from tests.toolkit.rfclib.test_phase42_b2_importer_fixes import do_import, doc

TITLE = "Synthetic Title Number 7"
GOOD = [["Request for Comments: 7", TITLE, "March 2003"], ["page two text"]]


@pytest.fixture
def docs_dir():
    d = get_config().storage.docs_dir
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()


@pytest.fixture
def rfc7(db, tmp_path, monkeypatch):
    monkeypatch.setenv("PATROLL_RFC_MIRROR", str(tmp_path / "m"))  # where the kept .txt is checked
    do_import(db, tmp_path, {7: b"Request for Comments: 7\n\nSynthetic Title Number 7\n\n1.  Intro\n\n   text\n"})
    return doc(db, 7)


def put(docs_dir, name, pages=GOOD, raw=None):
    (docs_dir / name).write_bytes(raw if raw is not None else make_pdf(pages))
    return name


def action_item(n=7):
    return (f"Before submitting: download the PDF from https://www.rfc-editor.org/rfc/rfc{n}.pdf and attach it "
            "(contest rules require a PDF).")


class TestAttach:
    def test_verified_pdf_is_stored_with_its_sha256_and_the_action_item_goes(self, db, rfc7, docs_dir):
        assert source_file_status(db, rfc7["document_id"]).flag == action_item()
        raw = make_pdf(GOOD)
        put(docs_dir, "rfc7.pdf", raw=raw)
        status = attach_library_pdf(db, 7, "rfc7.pdf")
        assert status.status == PDF_KEPT and status.flag is None and not status.needs_human_review
        assert status.sha256 == hashlib.sha256(raw).hexdigest()
        row = doc(db, 7)
        assert row["pdf_path"] == "rfc7.pdf" and row["pdf_sha256"] == hashlib.sha256(raw).hexdigest()
        # the imported text file record is untouched
        assert row["file_path"] == "rfc7.txt" and row["source_file_sha256"] == rfc7["source_file_sha256"]
        assert source_file_status(db, row["document_id"]).status == PDF_KEPT

    def test_the_text_file_status_still_applies_without_a_pdf(self, db, rfc7, docs_dir, tmp_path):
        assert source_file_status(db, rfc7["document_id"], library_root=tmp_path / "m").status == FILE_KEPT_NOT_PDF

    def test_title_and_number_are_both_required(self, db, rfc7, docs_dir):
        put(docs_dir, "a.pdf", [["Request for Comments: 8", TITLE]])
        with pytest.raises(LibraryPdfError, match="RFC 7"):
            attach_library_pdf(db, 7, "a.pdf")
        put(docs_dir, "b.pdf", [["Request for Comments: 7", "Some Other Document Entirely"]])
        with pytest.raises(LibraryPdfError, match="title"):
            attach_library_pdf(db, 7, "b.pdf")
        assert doc(db, 7)["pdf_sha256"] is None

    def test_number_forms_in_the_pdf_text(self, db, rfc7, docs_dir):
        put(docs_dir, "c.pdf", [["RFC 7", "Synthetic Title", "Number 7"]])
        assert attach_library_pdf(db, 7, "c.pdf").status == PDF_KEPT

    def test_not_a_pdf_missing_unsafe_and_unreadable_are_refused(self, db, rfc7, docs_dir):
        put(docs_dir, "t.pdf", raw=b"just text, not a PDF")
        with pytest.raises(LibraryPdfError, match="PDF"):
            attach_library_pdf(db, 7, "t.pdf")
        with pytest.raises(LibraryPdfError, match="not found"):
            attach_library_pdf(db, 7, "nope.pdf")
        for bad in ("../x.pdf", "/etc/passwd", ""):
            with pytest.raises(LibraryPdfError, match="not allowed"):
                attach_library_pdf(db, 7, bad)
        put(docs_dir, "g.pdf", raw=b"%PDF-1.4\n garbage garbage")
        with pytest.raises(LibraryPdfError):
            attach_library_pdf(db, 7, "g.pdf")
        put(docs_dir, "r.txt", raw=make_pdf(GOOD))
        with pytest.raises(LibraryPdfError, match="\\.pdf"):
            attach_library_pdf(db, 7, "r.txt")
        assert doc(db, 7)["pdf_sha256"] is None

    def test_unknown_rfc_is_refused(self, db, rfc7, docs_dir):
        put(docs_dir, "a.pdf")
        with pytest.raises(LibraryPdfError, match="RFC 99"):
            attach_library_pdf(db, 99, "a.pdf")

    def test_reattaching_replaces_the_pdf(self, db, rfc7, docs_dir):
        put(docs_dir, "one.pdf")
        attach_library_pdf(db, 7, "one.pdf")
        raw2 = make_pdf(GOOD + [["third page"]])
        put(docs_dir, "two.pdf", raw=raw2)
        attach_library_pdf(db, 7, "two.pdf")
        assert doc(db, 7)["pdf_sha256"] == hashlib.sha256(raw2).hexdigest()

    def test_two_versions_of_an_rfc_are_ambiguous(self, db, rfc7, docs_dir):
        put(docs_dir, "one.pdf")
        db.execute("INSERT INTO documents (document_id, source_id, source_identifier, content_hash, origin) "
                   "VALUES ('second', ?, 'RFC 7', ?, 'library')", (rfc7["source_id"], "1" * 64))
        with pytest.raises(LibraryPdfError, match="more than one"):
            attach_library_pdf(db, 7, "one.pdf")

    def test_changed_or_missing_pdf_is_flagged_afterwards(self, db, rfc7, docs_dir):
        put(docs_dir, "one.pdf")
        attach_library_pdf(db, 7, "one.pdf")
        put(docs_dir, "one.pdf", GOOD + [["tampered"]])
        s = source_file_status(db, rfc7["document_id"])
        assert s.status == FILE_CHANGED and "needs human review" in s.flag
        (docs_dir / "one.pdf").unlink()
        s = source_file_status(db, rfc7["document_id"])
        assert s.status == FILE_MISSING and "needs human review" in s.flag

    def test_contest_level_attach_still_refuses_library_documents_and_points_here(self, db, rfc7, docs_dir):
        from toolkit.rfclib.sourcefiles import attach_source_file
        put(docs_dir, "one.pdf")
        with pytest.raises(SourceFileError, match="attach_library_pdf"):
            attach_source_file(db, rfc7["document_id"], "one.pdf")

    def test_pdf_path_and_hash_go_together(self, db, rfc7):
        import sqlite3
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE documents SET pdf_path = 'x.pdf' WHERE document_id = ?", (rfc7["document_id"],))


