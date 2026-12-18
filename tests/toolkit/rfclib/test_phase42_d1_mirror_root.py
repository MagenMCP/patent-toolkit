"""Phase 4.2 small fix: d1_mirror_root."""

from __future__ import annotations


from datetime import date

import pytest

from toolkit.common.config import get_config
from toolkit.rfclib.rfc_import import build_rfc_pages, import_rfc_mirror
from toolkit.rfclib.search import LibrarySearcher
from toolkit.common.ids import UUIDStr
from toolkit.rfclib.pages import page_map_status
from toolkit.rfclib.tokenizer import BM25Parameters
from toolkit.rfclib.sourcefiles import FILE_KEPT_NOT_PDF, FILE_MISSING, source_file_status
from tests.toolkit.rfclib.test_phase42_b2_importer_fixes import doc, do_import, make_mirror


class TestRecordedMirrorRoot:
    BODY = b"Request for Comments: 7\n\nSynthetic Title Number 7\n\n1.  Intro\n\n   text\n"

    def test_the_import_records_where_the_mirror_was(self, db, tmp_path, monkeypatch):
        monkeypatch.delenv("PATROLL_RFC_MIRROR", raising=False)
        do_import(db, tmp_path, {7: self.BODY})
        assert db.query_one("SELECT root_path FROM libraries WHERE name = 'rfc'")["root_path"] == str(
            (tmp_path / "m").resolve())

    def test_file_checks_use_it_without_any_configuration(self, db, tmp_path, monkeypatch):
        monkeypatch.delenv("PATROLL_RFC_MIRROR", raising=False)
        do_import(db, tmp_path, {7: self.BODY})
        st = source_file_status(db, doc(db, 7)["document_id"])
        assert st.status == FILE_KEPT_NOT_PDF and st.flag.startswith("Before submitting: download the PDF")
        assert "not configured" not in st.flag

    def test_the_recorded_root_wins_over_the_environment(self, db, tmp_path, monkeypatch):
        do_import(db, tmp_path, {7: self.BODY})
        monkeypatch.setenv("PATROLL_RFC_MIRROR", str(tmp_path / "elsewhere"))
        assert source_file_status(db, doc(db, 7)["document_id"]).status == FILE_KEPT_NOT_PDF

    def test_a_moved_mirror_is_flagged_as_missing(self, db, tmp_path, monkeypatch):
        monkeypatch.delenv("PATROLL_RFC_MIRROR", raising=False)
        do_import(db, tmp_path, {7: self.BODY})
        (tmp_path / "m" / "rfc7.txt").unlink()
        st = source_file_status(db, doc(db, 7)["document_id"])
        assert st.status == FILE_MISSING and "missing from the library mirror" in st.flag

    def test_an_explicit_root_still_wins(self, db, tmp_path):
        do_import(db, tmp_path, {7: self.BODY})
        other = tmp_path / "other"
        other.mkdir()
        assert source_file_status(db, doc(db, 7)["document_id"], library_root=other).status == FILE_MISSING

    def test_a_reimport_from_another_directory_updates_the_root(self, db, tmp_path):
        do_import(db, tmp_path, {7: self.BODY})
        mirror2 = make_mirror(tmp_path / "m2", {7: self.BODY})
        import_rfc_mirror(db, mirror2, report_dir=tmp_path / "r")
        assert db.query_one("SELECT root_path FROM libraries")["root_path"] == str(mirror2.resolve())


