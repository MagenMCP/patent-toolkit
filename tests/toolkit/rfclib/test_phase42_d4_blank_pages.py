"""Phase 4.2 small fix: d4_blank_pages."""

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


def page(label, body="text"):
    return f"{body}\n\nWriter        [Page {label}]\n" if label else f"{body}\n"


class TestWhitespaceOnlyLeadingPages:
    def labels(self, parts):
        pages, labels, problem = build_rfc_pages("\f".join(parts))
        return pages, labels, problem

    def test_cover_then_blank_page_then_roman_then_arabic(self):  # the shape of RFC 793
        _, labels, problem = self.labels(["cover text\n", "\n", page("i"), page("ii"), page("1"), page("2")])
        assert problem is None and labels == [None, None, "i", "ii", "1", "2"]

    def test_the_exact_rfc_793_shape_blank_page_between_roman_and_arabic_pages(self):
        _, labels, problem = self.labels(
            ["cover text\n", "\n", page("i"), page("ii"), page("iii"), "\n", page("1"), page("2")])
        assert problem is None and labels == [None, None, "i", "ii", "iii", None, "1", "2"]

    def test_a_blank_page_between_roman_pages_is_also_accepted(self):
        assert self.labels(["cover\n", page("i"), "\n", page("ii"), page("1")])[2] is None

    def test_blank_pages_without_a_cover(self):
        _, labels, problem = self.labels(["\n", "  \n \n", page("1"), page("2")])
        assert problem is None and labels == [None, None, "1", "2"]

    def test_blank_before_the_cover(self):
        _, labels, problem = self.labels(["\n", "cover text\n", page("1")])
        assert problem is None and labels == [None, None, "1"]

    def test_two_unnumbered_pages_with_text_are_still_rejected(self):
        assert self.labels(["cover text\n", "second page with text\n", page("1")])[0] is None

    def test_a_blank_page_after_numbering_started_is_rejected(self):
        assert self.labels([page("1"), "\n", page("2")])[0] is None

    def test_only_blank_pages_before_numbers_do_not_count_as_a_cover_twice(self):
        assert self.labels(["cover\n", "\n", "\n", page("1")])[2] is None

    def test_the_page_ranges_still_tile_the_text(self):
        text = "\f".join(["cover\n", "\n", page("i"), page("1")])
        pages, _, _ = build_rfc_pages(text)
        assert pages[0][1] == 0 and pages[-1][2] == len(text)
        assert all(a[2] == b[1] for a, b in zip(pages, pages[1:]))

    def test_an_imported_rfc_with_that_shape_has_a_valid_map_and_a_quote_on_a_numbered_page_is_located(
            self, db, tmp_path):
        from toolkit.rfclib.pages import PageLocator
        text = "Request for Comments: 7\n\ncover\f\n\f" + page("i", "front") + "\f" + page("1", "Real body here")
        do_import(db, tmp_path, {7: text.encode()})
        d = doc(db, 7)
        assert page_map_status(db, d["document_id"]).status == "page_map"
        pos = d["content_text"].index("Real body here")
        assert PageLocator(db).locate(d["document_id"], pos, pos + 5).label == "page 1 (RFC printed page)"
        pos = d["content_text"].index("front")
        assert PageLocator(db).locate(d["document_id"], pos, pos + 5).label == "page i (RFC printed page)"


class TestReimportRefreshesThePageMap:
    def test_an_unchanged_file_gets_its_page_map_rebuilt_on_reimport(self, db, tmp_path):
        text = "Request for Comments: 7\n\ncover\f\n\f" + page("i", "front") + "\f" + page("1", "Real body here")
        do_import(db, tmp_path, {7: text.encode()})
        d = doc(db, 7)
        db.execute("UPDATE documents SET page_map_json = NULL WHERE document_id = ?", (d["document_id"],))  # a map from an older builder
        do_import(db, tmp_path, {7: text.encode()})
        assert page_map_status(db, doc(db, 7)["document_id"]).status == "page_map"
