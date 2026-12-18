"""Patent PDF import: kind, text, column/line and paragraph maps, front-page priority dates, OCR tolerance.
Moved from tests/unit/test_chart_check.py (section A and the front-page / OCR cases) and
tests/unit/test_stage4_part2_item4_pages.py (extraction)."""

from __future__ import annotations

import pytest

from toolkit.common.config import get_config
from toolkit.pdflocate.patentpdf import KIND_APPLICATION, KIND_GRANTED, import_pdf
from toolkit.pdflocate.rules import LocateRules

from tests.toolkit.pdf_fixtures import (THREE_PAGES, application_pdf_bytes, make_pdf, patent_pdf_bytes,
                                        patent_pdf_two_column_front)

@pytest.fixture
def rules():
    return LocateRules()


@pytest.fixture
def patent_pdf(tmp_path):
    p = tmp_path / "patent.pdf"
    p.write_bytes(patent_pdf_bytes())
    return p


@pytest.fixture
def app_pdf(tmp_path):
    p = tmp_path / "app.pdf"
    p.write_bytes(application_pdf_bytes())
    return p


@pytest.fixture
def docs_dir():
    d = get_config().storage.docs_dir
    d.mkdir(parents=True, exist_ok=True)
    return d.resolve()


def test_granted_patent_maps(patent_pdf, rules):
    doc = import_pdf(patent_pdf, rules)
    assert doc.kind == KIND_GRANTED and doc.location_map_available
    assert sorted(doc.columns) == [1, 2, 3, 4]
    assert len(doc.sha256) == 64 and doc.text_sha256
    by_text = {doc.text[s:e]: (c, ln) for s, e, c, ln in doc.lines}
    assert by_text["server. The server encrypts the ticket"] == (1, 3)
    assert by_text["A transmitter radiates the beacon frame"] == (1, 15)
    assert by_text["The cache holds recent tickets for a"] == (2, 1)
    assert by_text["Roses need full sun and regular water"] == (3, 15)
    assert "US 9,999,321" not in doc.text.split("A session ticket")[-1]  # running header is not body text


def test_granted_patent_priority_date_from_front_page(patent_pdf, rules):
    doc = import_pdf(patent_pdf, rules)
    assert doc.priority_dates == ["2011-06-09"]  # field (60), not the filing date


def test_application_maps_and_priority(app_pdf, rules):
    doc = import_pdf(app_pdf, rules)
    assert doc.kind == KIND_APPLICATION and sorted(doc.paragraphs) == [1, 2, 3, 4, 5, 6]
    s, e = doc.paragraphs[2]
    assert "mobile terminal receives operation" in doc.text[s:e] and "[0003]" not in doc.text[s:e]
    assert doc.priority_dates == ["2013-09-10"]
    assert doc.abstract and "selects a program" in doc.text[doc.abstract[0]:doc.abstract[1]]
    assert sorted(doc.claims) == [1, 2]


def test_application_without_paragraph_numbers_has_no_map(tmp_path, rules):
    p = tmp_path / "a.pdf"
    p.write_bytes(application_pdf_bytes(paragraphs=False))
    doc = import_pdf(p, rules)
    assert not doc.location_map_available and doc.paragraphs == {}
    assert any("unavailable" in n for n in doc.notes)  # fail closed: stated, never invented


def test_missing_margin_numbers_leave_columns_but_no_lines(tmp_path, rules):
    p = tmp_path / "p.pdf"
    p.write_bytes(patent_pdf_bytes(margin_numbers=False))
    doc = import_pdf(p, rules)
    assert doc.columns and all(r[3] is None for r in doc.lines)
    assert any("line map unavailable" in n for n in doc.notes)


def test_inconsistent_column_numbers_are_not_mapped(tmp_path, rules):
    from tests.toolkit.pdf_fixtures import PATENT_COLUMNS
    cols = {1: PATENT_COLUMNS[1], 2: PATENT_COLUMNS[2], 3: PATENT_COLUMNS[3], 4: PATENT_COLUMNS[4],
            9: PATENT_COLUMNS[1], 10: PATENT_COLUMNS[2]}
    p = tmp_path / "p.pdf"
    p.write_bytes(patent_pdf_bytes(cols))
    doc = import_pdf(p, rules)
    assert sorted(doc.columns) == [1, 2, 3, 4]  # the page that breaks the sequence is dropped, not guessed
    assert any("do not fit the sequence" in n for n in doc.notes)


def test_non_pdf_is_refused(tmp_path, rules):
    from toolkit.pdflocate.patentpdf import PatentPdfError
    p = tmp_path / "x.pdf"
    p.write_bytes(b"not a pdf")
    with pytest.raises(PatentPdfError):
        import_pdf(p, rules)


def test_front_page_dates_two_columns_field_65_ignored_and_source_named(tmp_path, rules):
    p = tmp_path / "front.pdf"
    p.write_bytes(patent_pdf_two_column_front())
    doc = import_pdf(p, rules)
    assert doc.priority_dates == ["2011-06-09"]  # "Jun.9," wrapped to "2011."; (65) Apr. 16, 2013 is not priority
    assert "(60)" in doc.priority_source and "provisional" in doc.priority_source.lower()


def test_application_priority_source_is_field_30(app_pdf, rules):
    doc = import_pdf(app_pdf, rules)
    assert doc.priority_dates == ["2013-09-10"] and "(30)" in doc.priority_source


def test_margin_numbers_stuck_to_a_text_line_are_separated(tmp_path, rules):
    p = tmp_path / "m.pdf"
    p.write_bytes(patent_pdf_bytes(merged=(5, 10, 15)))
    doc = import_pdf(p, rules)
    assert not any("line map unavailable" in n for n in doc.notes), doc.notes
    assert "  10 " not in doc.text and "-  5 " not in doc.text and "-  15 " not in doc.text
    by_text = {doc.text[s:e]: (c, ln) for s, e, c, ln in doc.lines}
    assert by_text["The weather today is sunny with a light"] == (1, 17)
    merged_lines = sorted(ln for s, e, c, ln in doc.lines if c == 1 and doc.text[s:e] == "x" * 43 + "-")
    assert merged_lines == [5, 10, 15]  # the margin numbers stuck to the text were read as margin numbers


def test_ocr_paragraph_markers(tmp_path, rules):
    p = tmp_path / "a.pdf"
    p.write_bytes(application_pdf_bytes(ocr_markers=True))
    doc = import_pdf(p, rules)
    assert sorted(doc.paragraphs) == [1, 2, 3, 4, 5, 6], doc.notes


class TestExtraction:
    def test_pages_are_contiguous_ranges_of_the_extracted_text(self, docs_dir):
        from toolkit.common.security import DocumentParserSafety
        (docs_dir / "ref.pdf").write_bytes(make_pdf(THREE_PAGES))
        text, pages = DocumentParserSafety.extract_pdf_text_and_pages(docs_dir / "ref.pdf")
        assert [p[0] for p in pages] == [1, 2, 3]
        assert pages[0][1] == 0 and pages[-1][2] == len(text)
        assert all(a[2] == b[1] for a, b in zip(pages, pages[1:]))
        for (n, s, e), word in zip(pages, ("Page one", "Page two", "Page three")):
            assert word in text[s:e] and text[s:e].count("Page ") == 1
        assert DocumentParserSafety.extract_text_pdfminer(docs_dir / "ref.pdf") == text

