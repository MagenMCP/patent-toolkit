"""NEW tests (not ported): the pure page-map record and the reference store, which had no direct tests before."""

from __future__ import annotations

import json

import pytest

from toolkit.pdflocate import PatentPdfError, check_record, import_pdf, make_record, store_record
from tests.toolkit.pdf_fixtures import patent_pdf_bytes

TEXT = "Page one text.\nPage two text.\nPage three."
PAGES = [(1, 0, 15), (2, 15, 30), (3, 30, len(TEXT))]


def test_a_record_round_trips_and_is_valid_for_its_text():
    rec, why = check_record(json.dumps(make_record(TEXT, PAGES)), TEXT)
    assert why is None and [p[0] for p in rec["pages"]] == [1, 2, 3]


def test_changed_text_or_altered_map_is_invalid_not_a_crash():
    raw = make_record(TEXT, PAGES)
    assert check_record(json.dumps(raw), TEXT + "!")[0] is None
    raw["pages"][1][1] = 14
    rec, why = check_record(json.dumps(raw), TEXT)
    assert rec is None and "altered" in why
    assert check_record("{not json", TEXT) == (None, "the page map is unreadable")
    assert check_record(None, TEXT) == (None, None)  # no map at all is not an error


def test_non_contiguous_pages_are_refused():
    raw = make_record(TEXT, [(1, 0, 10), (2, 12, len(TEXT))])
    rec, why = check_record(json.dumps(raw), TEXT)
    assert rec is None and "contiguous" in why


def test_store_record_writes_json_and_pdf_copy_and_refuses_bad_labels(tmp_path):
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(patent_pdf_bytes())
    doc = import_pdf(pdf)
    out = store_record(doc, "321", pdf, tmp_path / "refs")
    rec = json.loads(out.read_text())
    assert rec["kind"] == "granted_patent" and rec["location_status"] == "available" and rec["pdf_sha256"]
    assert (tmp_path / "refs" / "321.pdf").read_bytes() == pdf.read_bytes()
    for bad in ("../x", "a/b", "", "x" * 33):
        with pytest.raises(PatentPdfError):
            store_record(doc, bad, pdf, tmp_path / "refs")
