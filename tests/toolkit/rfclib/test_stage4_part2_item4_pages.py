"""Stage 4.1 part 2, item 4 (page numbers): a page map from the PDF's own pages, fingerprinted with the text."""

from __future__ import annotations

import json

import pytest

from toolkit.common.config import get_config
from tests.toolkit.pdf_fixtures import THREE_PAGES, make_pdf


@pytest.fixture
def docs_dir():
    d = get_config().storage.docs_dir
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()


@pytest.fixture
def pdf_doc(db, sample_contest_id, make_contest, make_source, make_document, docs_dir):
    """A document whose stored text is what its kept PDF extracts to."""
    from toolkit.common.security import DocumentParserSafety
    (docs_dir / "ref.pdf").write_bytes(make_pdf(THREE_PAGES))
    text, _ = DocumentParserSafety.extract_pdf_text_and_pages(docs_dir / "ref.pdf")
    make_contest(sample_contest_id)
    src = make_source("Manual", "manual", 0.9)
    doc = make_document(src, "PDF-1", "PDF one", text=text, contest_id=sample_contest_id)
    return doc, text


def attach(db, doc):
    from toolkit.rfclib.sourcefiles import attach_source_file
    return attach_source_file(db, doc, "ref.pdf")


class TestRecord:
    def test_recording_stores_a_fingerprinted_map(self, db, pdf_doc):
        from toolkit.rfclib.pages import page_map_status, record_page_map
        doc, text = pdf_doc
        attach(db, doc)
        record_page_map(db, doc)
        stored = json.loads(db.query_one("SELECT page_map_json FROM documents")["page_map_json"])
        assert len(stored["pages"]) == 3 and stored["fingerprint"] and stored["text_sha256"]
        assert page_map_status(db, doc).status == "page_map"

    @pytest.mark.parametrize("case", ["no_pdf", "text_differs", "file_changed"])
    def test_refused_when_the_map_cannot_be_shown_to_match(self, db, pdf_doc, docs_dir, case):
        from toolkit.rfclib.pages import PageMapError, page_map_status, record_page_map
        doc, text = pdf_doc
        if case != "no_pdf":
            attach(db, doc)
        if case == "text_differs":
            db.execute("UPDATE documents SET content_text = ? WHERE document_id = ?", (text + " edit", str(doc)))
        if case == "file_changed":
            (docs_dir / "ref.pdf").write_bytes(make_pdf(THREE_PAGES) + b"\n% tampered")
        with pytest.raises(PageMapError):
            record_page_map(db, doc)
        assert db.query_one("SELECT page_map_json FROM documents")["page_map_json"] is None
        assert page_map_status(db, doc).status == "no_page_map"

    def test_attaching_another_file_drops_the_old_map(self, db, pdf_doc, docs_dir):
        from toolkit.rfclib.pages import page_map_status, record_page_map
        doc, _ = pdf_doc
        attach(db, doc)
        record_page_map(db, doc)
        (docs_dir / "other.pdf").write_bytes(make_pdf([["Different."]]))
        from toolkit.rfclib.sourcefiles import attach_source_file
        attach_source_file(db, doc, "other.pdf")
        assert page_map_status(db, doc).status == "no_page_map"


class TestLocate:
    @pytest.fixture
    def mapped(self, db, pdf_doc):
        from toolkit.rfclib.pages import PageLocator, record_page_map
        doc, text = pdf_doc
        attach(db, doc)
        record_page_map(db, doc)
        return doc, text, PageLocator(db)

    def span(self, text, a, b):
        s = text.index(a)
        return s, text.index(b, s) + len(b)

    def test_a_quote_inside_a_page(self, mapped):
        doc, text, loc = mapped
        s, e = self.span(text, "The client presents", "decrypts it.")
        r = loc.locate(doc, s, e)
        assert r.label == "page 2 (from PDF page map)" and r.flag is None

    def test_a_quote_across_a_page_break_gives_a_range(self, mapped):
        doc, text, loc = mapped
        s, e = self.span(text, "known only to the server.", "Page two describes")
        assert "\x0c" in text[s:e] or "\n" in text[s:e]
        assert loc.locate(doc, s, e).label == "pages 1-2 (from PDF page map)"
        s, e = self.span(text, "decrypts it.", "Page three")
        assert loc.locate(doc, s, e).label == "pages 2-3 (from PDF page map)"

    def test_first_and_last_character_of_the_document(self, mapped):
        doc, text, loc = mapped
        assert loc.locate(doc, 0, 4).label == "page 1 (from PDF page map)"
        assert loc.locate(doc, len(text) - 3, len(text)).label.startswith("page 3")

    def test_changed_text_invalidates_the_map(self, db, mapped):
        from toolkit.rfclib.pages import PageLocator, page_map_status
        doc, text, _ = mapped
        db.execute("UPDATE documents SET content_text = ? WHERE document_id = ?", ("X" + text, str(doc)))
        r = PageLocator(db).locate(doc, 5, 20)
        assert r.label is None and "needs human review" in r.flag and "changed" in r.flag
        st = page_map_status(db, doc)
        assert st.status == "page_map_invalid" and "needs human review" in st.flag

    def test_a_tampered_map_is_invalid(self, db, mapped):
        from toolkit.rfclib.pages import PageLocator
        doc, text, _ = mapped
        m = json.loads(db.query_one("SELECT page_map_json FROM documents")["page_map_json"])
        m["pages"][0][2] += 1
        m["pages"][1][1] += 1
        db.execute("UPDATE documents SET page_map_json = ?", (json.dumps(m),))
        r = PageLocator(db).locate(doc, 5, 20)
        assert r.label is None and r.flag

    def test_garbage_in_the_map_column_is_invalid_not_a_crash(self, db, mapped):
        from toolkit.rfclib.pages import PageLocator
        doc, _, _ = mapped
        db.execute("UPDATE documents SET page_map_json = ?", ("[1,2,3]",))
        r = PageLocator(db).locate(doc, 5, 20)
        assert r.label is None and "needs human review" in r.flag

    def test_without_a_map_the_locator_stays_estimated(self, db, pdf_doc):
        from toolkit.rfclib.pages import PageLocator
        doc, _ = pdf_doc
        r = PageLocator(db).locate(doc, 5, 20)
        assert r.label is None and r.flag is None

    def test_a_malformed_map_cannot_be_stored(self, db, pdf_doc):
        import sqlite3
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE documents SET page_map_json = 'not json'")


