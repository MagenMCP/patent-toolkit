"""Phase 4.2 step B: RFC importer from a local mirror directory (fixture mirror, no network)."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from toolkit.rfclib.rfc_import import (
    LibraryImportError, build_rfc_page_map, import_rfc_mirror, parse_rfc_index)
from toolkit.common.ids import UUIDStr
from toolkit.rfclib.pages import PageLocator, page_map_status

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "rfc_mirror"


@pytest.fixture
def mirror(tmp_path):
    dest = tmp_path / "mirror"
    shutil.copytree(FIXTURE, dest)
    return dest


@pytest.fixture
def run(db, mirror, tmp_path):
    def _run(**kw):
        return import_rfc_mirror(db, kw.pop("mirror", mirror), report_dir=tmp_path / "reports", **kw)
    return _run


def outcomes(report):
    return {e["rfc"]: e["outcome"] for e in report.entries}


class TestIndexParsing:
    def test_entries_parsed(self):
        entries, not_issued, bad = parse_rfc_index((FIXTURE / "rfc-index.xml").read_bytes())
        e = entries[101]
        assert e.title == "Synthetic Gizmo Handshake" and e.authors == ["A. Writer", "B. Coauthor"]
        assert (e.year, e.month) == (2003, 3) and e.date_text == "2003-03"
        assert e.obsoletes == ["RFC 50"] and e.updated_by == ["RFC 110"]
        assert e.status == "PROPOSED STANDARD"
        assert entries[107].date_text == "1999" and entries[108].date_text is None
        assert not_issued == [109]
        assert len(bad) == 1 and "RFCX" in bad[0]

    def test_doctype_and_entities_are_refused(self):
        evil = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rfc-index/>'
        with pytest.raises(LibraryImportError):
            parse_rfc_index(evil)

    def test_unreadable_or_empty_index_is_refused(self):
        for raw in (b"", b"<rfc-index", b"<other/>", b'<rfc-index xmlns="http://www.rfc-editor.org/rfc-index"/>'):
            with pytest.raises(LibraryImportError):
                parse_rfc_index(raw)


class TestPageMap:
    def test_printed_footers_match_form_feeds(self):
        text = (FIXTURE / "rfc101.txt").read_text()
        pages, problem = build_rfc_page_map(text)
        assert problem is None and [p[0] for p in pages] == [1, 2, 3]
        assert pages[0][1] == 0 and pages[-1][2] == len(text)
        assert all(a[2] == b[1] for a, b in zip(pages, pages[1:]))

    def test_no_form_feed_no_map(self):
        pages, problem = build_rfc_page_map((FIXTURE / "rfc102.txt").read_text())
        assert pages is None and "form-feed" in problem

    def test_footer_numbers_must_match_form_feed_count(self):
        pages, problem = build_rfc_page_map((FIXTURE / "rfc110.txt").read_text())
        assert pages is None and "[Page" in problem

    def test_a_page_without_a_footer_is_a_mismatch(self):
        pages, problem = build_rfc_page_map("one\n[Page 1]\n\fno footer here\n")
        assert pages is None and problem

    def test_trailing_form_feed_is_not_an_extra_page(self):
        pages, problem = build_rfc_page_map("a\n[Page 1]\n\fb\n[Page 2]\n\f")
        assert problem is None and [p[0] for p in pages] == [1, 2]


class TestImport:
    def test_every_outcome_is_reported(self, run):
        report = run()
        assert outcomes(report) == {
            101: "imported", 102: "imported", 103: "imported", 104: "skipped_garbled",
            105: "skipped_number_mismatch", 106: "skipped_missing_file", 107: "imported", 108: "imported",
            109: "not_issued", 110: "imported", 111: "skipped_not_in_index"}
        assert report.counts["imported"] == 6 and report.counts["skipped_garbled"] == 1
        assert report.bad_index_entries and "RFCX" in report.bad_index_entries[0]
        assert all(e["reason"] for e in report.entries if e["outcome"].startswith("skipped"))

    def test_report_is_written_next_to_the_reports_dir_and_is_json(self, run, tmp_path):
        report = run()
        path = Path(report.report_path)
        assert path.parent == tmp_path / "reports" and path.name.startswith("library_import_")
        data = json.loads(path.read_text())
        assert data["counts"]["imported"] == 6 and data["index_sha256"] == hashlib.sha256(
            (FIXTURE / "rfc-index.xml").read_bytes()).hexdigest()

    def test_document_row(self, run, db):
        run()
        row = db.query_one("SELECT * FROM documents WHERE source_identifier = 'RFC 101'")
        raw = (FIXTURE / "rfc101.txt").read_bytes()
        assert row["origin"] == "library" and row["contest_id"] is None
        assert row["title"] == "Synthetic Gizmo Handshake"
        assert json.loads(row["authors_json"]) == ["A. Writer", "B. Coauthor"]
        assert row["source_file_sha256"] == hashlib.sha256(raw).hexdigest()
        assert row["content_text"] == raw.decode() and row["file_path"] == "rfc101.txt"
        assert row["publication_date"] is None  # a month is never completed to a day
        meta = json.loads(row["metadata_json"])
        assert meta["rfc_number"] == 101 and meta["obsoletes"] == ["RFC 50"] and meta["updated_by"] == ["RFC 110"]
        assert meta["status"] == "PROPOSED STANDARD" and "contest_id" not in meta

    def test_publication_record_has_month_precision_and_source(self, run, db):
        run()
        rows = db.query("SELECT a.* FROM document_availability a JOIN documents d USING (document_id) "
                        "WHERE d.source_identifier = 'RFC 101'")
        assert len(rows) == 1
        assert (rows[0]["kind"], rows[0]["date_text"], rows[0]["source"]) == (
            "publication_record", "2003-03", "RFC Editor index")
        year = db.query_one("SELECT a.date_text FROM document_availability a JOIN documents d USING (document_id) "
                            "WHERE d.source_identifier = 'RFC 107'")
        assert year["date_text"] == "1999"
        none = db.query("SELECT 1 FROM document_availability a JOIN documents d USING (document_id) "
                        "WHERE d.source_identifier = 'RFC 108'")
        assert none == []

    def test_page_map_labelled_and_located(self, run, db):
        run()
        doc = db.query_one("SELECT document_id, content_text FROM documents WHERE source_identifier = 'RFC 101'")
        assert page_map_status(db, doc["document_id"]).status == "page_map"
        text = doc["content_text"]
        loc = PageLocator(db)
        pos = text.index("The client sends a hello")
        assert loc.locate(doc["document_id"], pos, pos + 10).label == "page 2 (RFC printed page)"
        span = loc.locate(doc["document_id"], text.index("1. Introduction"), text.index("3. Security") + 5)
        assert span.label == "pages 1-3 (RFC printed page)"

    @pytest.mark.parametrize("rfc", ["RFC 102", "RFC 110"])
    def test_unverifiable_page_numbers_fall_back_and_flag(self, run, db, rfc):
        run()
        doc = db.query_one("SELECT document_id, page_map_json FROM documents WHERE source_identifier = ?", (rfc,))
        assert doc["page_map_json"] is None
        status = page_map_status(db, doc["document_id"])
        assert status.status == "page_map_invalid" and "needs human review" in status.flag
        loc = PageLocator(db).locate(doc["document_id"], 0, 5)
        assert loc.label is None and "needs human review" in loc.flag

    def test_skipped_files_leave_no_rows(self, run, db):
        run()
        have = {r["source_identifier"] for r in db.query("SELECT source_identifier FROM documents")}
        assert have == {"RFC 101", "RFC 102", "RFC 103", "RFC 107", "RFC 108", "RFC 110"}

    def test_rerun_is_idempotent(self, run, db):
        run()
        again = run()
        assert again.counts["unchanged"] == 6 and again.counts.get("imported", 0) == 0
        assert db.query_one("SELECT COUNT(*) AS n FROM documents")["n"] == 6
        assert db.query_one("SELECT COUNT(*) AS n FROM document_availability")["n"] == 5

    def test_changed_file_replaces_the_row_unless_a_contest_uses_it(self, run, db, mirror, make_contest, make_candidate):
        run()
        c = UUIDStr.generate()
        make_contest(c)
        used = db.query_one("SELECT document_id, source_id FROM documents WHERE source_identifier = 'RFC 101'")
        db.execute("INSERT INTO contest_documents (contest_id, document_id) VALUES (?, ?)",
                   (str(c), used["document_id"]))
        make_candidate(c, used["document_id"], used["source_id"], "RFC 101")
        (mirror / "rfc101.txt").write_text((mirror / "rfc101.txt").read_text().replace("hello", "howdy"))
        (mirror / "rfc102.txt").write_text((mirror / "rfc102.txt").read_text() + "\nEdited.\n")
        report = run()
        assert outcomes(report)[101] == "updated" and outcomes(report)[102] == "updated"
        assert db.query_one("SELECT COUNT(*) AS n FROM documents WHERE source_identifier = 'RFC 101'")["n"] == 2
        assert db.query_one("SELECT COUNT(*) AS n FROM documents WHERE source_identifier = 'RFC 102'")["n"] == 1

    def test_one_bad_file_never_aborts_the_run(self, run):
        assert run().counts["imported"] == 6

    def test_unreadable_index_aborts_before_any_write(self, run, db, mirror):
        (mirror / "rfc-index.xml").write_text("<rfc-index")
        with pytest.raises(LibraryImportError):
            run()
        assert db.query_one("SELECT COUNT(*) AS n FROM documents")["n"] == 0

    def test_missing_index_aborts(self, db, tmp_path):
        empty = tmp_path / "empty"
        empty.mkdir()
        with pytest.raises(LibraryImportError, match="rfc-index.xml"):
            import_rfc_mirror(db, empty, report_dir=tmp_path)

    def test_mirror_must_be_a_directory(self, db, tmp_path):
        with pytest.raises(LibraryImportError):
            import_rfc_mirror(db, tmp_path / "nope", report_dir=tmp_path)

    def test_symlink_escaping_the_mirror_is_refused(self, run, mirror, tmp_path):
        outside = tmp_path / "outside.txt"
        outside.write_text("Request for Comments: 111\n[Page 1]\n")
        (mirror / "rfc111.txt").unlink()
        (mirror / "rfc111.txt").symlink_to(outside)
        report = run()
        assert outcomes(report)[111] == "skipped_unsafe_path"

    def test_oversized_file_is_skipped(self, run, mirror, monkeypatch):
        from toolkit.common.config import get_config
        (mirror / "rfc102.txt").write_bytes(b"R" * (2 * 1024 * 1024))
        cfg = get_config().library.model_copy(update={"max_file_mb": 1})
        report = run(config=cfg)
        assert outcomes(report)[102] == "skipped_garbled"

    def test_import_is_a_single_source_and_offline(self, run, db):
        run()
        names = db.query("SELECT DISTINCT s.name, s.source_type FROM documents d JOIN sources s USING (source_id)")
        assert names == [{"name": "IETF RFC Editor", "source_type": "rfc"}]


class TestSourceFileStatusOfLibraryDocuments:
    def test_kept_text_file_is_checked_against_its_sha256(self, run, db, mirror):
        from toolkit.rfclib.sourcefiles import FILE_CHANGED, FILE_KEPT_NOT_PDF, source_file_status
        run()
        doc = db.query_one("SELECT document_id FROM documents WHERE source_identifier = 'RFC 101'")
        st = source_file_status(db, doc["document_id"], library_root=mirror)
        assert st.status == FILE_KEPT_NOT_PDF
        assert st.flag == ("Before submitting: download the PDF from https://www.rfc-editor.org/rfc/rfc101.pdf "
                           "and attach it (contest rules require a PDF).")
        (mirror / "rfc101.txt").write_text("changed")
        assert source_file_status(db, doc["document_id"], library_root=mirror).status == FILE_CHANGED


