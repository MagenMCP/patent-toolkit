"""RFC page maps with front matter: an optional unnumbered cover, roman pages in sequence, then arabic pages."""

from __future__ import annotations

import pytest

from toolkit.rfclib.rfc_import import build_rfc_pages
from toolkit.rfclib.pages import PageLocator, page_map_status
from tests.toolkit.rfclib.test_phase42_b2_importer_fixes import do_import, doc


def rfc_text(labels, cover=False):
    """One form-feed page per label; a label of None has no footer. cover=True prepends an unnumbered page."""
    pages = (["Network Working Group\nRequest for Comments: 7\n\nSynthetic cover page\n"] if cover else [])
    for i, lab in enumerate(labels):
        body = f"Body of the page labelled {lab}.\n"
        pages.append(body + (f"\n\nWriter        [Page {lab}]\n" if lab is not None else ""))
    return "\f".join(pages)


class TestSequence:
    def test_cover_then_roman_then_arabic(self):
        text = rfc_text(["i", "ii", "iii", "1", "2", "3"], cover=True)
        pages, labels, problem = build_rfc_pages(text)
        assert problem is None
        assert labels == [None, "i", "ii", "iii", "1", "2", "3"]
        assert [p[0] for p in pages] == [1, 2, 3, 4, 5, 6, 7]
        assert pages[0][1] == 0 and pages[-1][2] == len(text)

    def test_roman_without_cover(self):
        _, labels, problem = build_rfc_pages(rfc_text(["i", "ii", "1", "2"]))
        assert problem is None and labels == ["i", "ii", "1", "2"]

    def test_plain_arabic_and_arabic_with_cover(self):
        assert build_rfc_pages(rfc_text(["1", "2"]))[2] is None
        assert build_rfc_pages(rfc_text(["1", "2"], cover=True))[1] == [None, "1", "2"]

    def test_roman_numerals_beyond_the_simple_ones(self):
        romans = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi"]
        _, labels, problem = build_rfc_pages(rfc_text(romans + ["1"]))
        assert problem is None and labels == romans + ["1"]

    @pytest.mark.parametrize("labels", [
        ["i", "iii", "1"],            # roman skips
        ["ii", "iii", "1"],           # roman does not start at i
        ["i", "ii", "2", "3"],        # arabic does not start at 1
        ["i", "ii", "1", "3"],        # arabic skips
        ["i", "ii", "1", "ii"],       # roman after arabic
        ["1", "i", "2"],              # roman after arabic
        ["i", "ii"],                  # no arabic pages at all
        ["i", "i", "1"],              # repeated
        ["i", "iiii", "1"],           # not a roman numeral in the standard form
        ["i", "ii", "01", "2"],       # leading zero
    ])
    def test_out_of_sequence_labels_are_rejected(self, labels):
        pages, labels_out, problem = build_rfc_pages(rfc_text(labels))
        assert pages is None and labels_out is None and problem

    def test_two_unnumbered_leading_pages_with_text_are_rejected(self):  # whitespace-only ones are accepted (d4)
        text = "cover\f second page\n\fbody\n[Page i]\f body\n[Page 1]\n"
        assert build_rfc_pages(text)[0] is None

    def test_an_unnumbered_page_after_the_cover_is_rejected(self):
        assert build_rfc_pages(rfc_text(["1", None, "3"], cover=True))[0] is None

    def test_uppercase_roman_is_read_and_kept_as_printed(self):
        _, labels, problem = build_rfc_pages(rfc_text(["I", "II", "1"]))
        assert problem is None and labels == ["I", "II", "1"]


class TestLocator:
    @pytest.fixture
    def imported(self, db, tmp_path):
        text = rfc_text(["i", "ii", "1", "2"], cover=True)
        do_import(db, tmp_path, {7: text.encode()})
        return doc(db, 7)

    def label(self, db, d, needle, end=None):
        t = d["content_text"]
        s = t.index(needle)
        return PageLocator(db).locate(d["document_id"], s, s + (end or len(needle)))

    def test_printed_labels_are_used_exactly(self, db, imported):
        assert page_map_status(db, imported["document_id"]).status == "page_map"
        assert self.label(db, imported, "labelled ii").label == "page ii (RFC printed page)"
        assert self.label(db, imported, "labelled 2").label == "page 2 (RFC printed page)"

    def test_a_quote_across_pages_uses_both_labels(self, db, imported):
        t = imported["content_text"]
        s, e = t.index("labelled ii"), t.index("labelled 1") + 5
        loc = PageLocator(db).locate(imported["document_id"], s, e)
        assert loc.label == "pages ii-1 (RFC printed page)"

    def test_the_unnumbered_cover_gives_no_page_and_a_flag(self, db, imported):
        loc = self.label(db, imported, "Synthetic cover page")
        assert loc.label is None and "unnumbered" in loc.flag and "needs human review" in loc.flag

    def test_an_altered_label_list_invalidates_the_map(self, db, imported):
        import json
        rec = json.loads(imported["page_map_json"])
        rec["labels"][1] = "iv"
        db.execute("UPDATE documents SET page_map_json = ? WHERE document_id = ?",
                   (json.dumps(rec), imported["document_id"]))
        assert page_map_status(db, imported["document_id"]).status == "page_map_invalid"
