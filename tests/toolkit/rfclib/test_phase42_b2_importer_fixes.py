"""Phase 4.2 step B fixes found on the real mirror: header forms, fallback encodings, NUL padding,
section locators, shared submission PDF. Each test builds its own tiny mirror."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from toolkit.rfclib.rfc_import import import_rfc_mirror

INDEX_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n<rfc-index xmlns="http://www.rfc-editor.org/rfc-index">\n'


def make_mirror(root: Path, files: dict[int, bytes], titles: dict[int, str] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    xml = INDEX_HEAD
    for n, data in files.items():
        title = (titles or {}).get(n, f"Synthetic Title Number {n}")
        xml += (f"  <rfc-entry><doc-id>RFC{n:04d}</doc-id><title>{title}</title>"
                f"<author><name>A. Writer</name></author><date><month>March</month><year>2003</year></date>"
                f"<current-status>UNKNOWN</current-status></rfc-entry>\n")
        (root / f"rfc{n}.txt").write_bytes(data)
    (root / "rfc-index.xml").write_text(xml + "</rfc-index>\n")
    return root


def do_import(db, tmp_path, files, titles=None):
    mirror = make_mirror(tmp_path / "m", files, titles)
    return import_rfc_mirror(db, mirror, report_dir=tmp_path / "r")


def entry(report, n):
    return next(e for e in report.entries if e["rfc"] == n)


def doc(db, n):
    return db.query_one("SELECT * FROM documents WHERE source_identifier = ?", (f"RFC {n}",))


BODY = b"\n\nSome text of the synthetic document.\n"


class TestHeaderForms:
    @pytest.mark.parametrize("header", [
        b"RFC 7", b"RFC: 7", b"RFC-7", b"RFC-007", b"rfc 7", b"Request for Comments: 7",
        b"Request for Comment: 7", b"REQUEST FOR COMMENTS: 7", b"RFC #7"])
    def test_accepted_header_forms(self, db, tmp_path, header):
        report = do_import(db, tmp_path, {7: b"Network Working Group\n" + header + BODY})
        assert entry(report, 7)["outcome"] == "imported"
        assert "header did not state" not in " ".join(entry(report, 7).get("notes", []))

    def test_a_different_number_in_the_header_still_skips_even_if_the_title_matches(self, db, tmp_path):
        data = b"Request for Comments: 999\n\nSynthetic Title Number 7\n" + BODY
        report = do_import(db, tmp_path, {7: data})
        assert entry(report, 7)["outcome"] == "skipped_number_mismatch"
        assert "999" in entry(report, 7)["reason"]

    def test_no_header_number_matched_by_filename_and_index_title_is_flagged(self, db, tmp_path):
        data = b"\n\n  Loader Debugger Protocol\n\n  Christopher Welles\n" + BODY
        report = do_import(db, tmp_path, {7: data}, {7: "Loader Debugger Protocol"})
        e = entry(report, 7)
        assert e["outcome"] == "imported"
        assert "header did not state its RFC number; matched by filename and index title" in e["notes"]
        assert "header did not state its RFC number; matched by filename and index title" in json.loads(
            doc(db, 7)["metadata_json"])["import_flags"]

    def test_title_matching_ignores_case_punctuation_and_line_breaks(self, db, tmp_path):
        data = b"\n   LOADER-DEBUGGER\n   protocol!\n" + BODY
        report = do_import(db, tmp_path, {7: data}, {7: "Loader Debugger Protocol"})
        assert entry(report, 7)["outcome"] == "imported"

    def test_title_far_from_the_top_does_not_count(self, db, tmp_path):
        data = b"\n" * 6000 + b"Loader Debugger Protocol\n"
        report = do_import(db, tmp_path, {7: data}, {7: "Loader Debugger Protocol"})
        assert entry(report, 7)["outcome"] == "skipped_number_mismatch"

    def test_one_word_titles_are_too_weak_to_match(self, db, tmp_path):
        report = do_import(db, tmp_path, {7: b"Timetable\n" + BODY}, {7: "Timetable"})
        assert entry(report, 7)["outcome"] == "skipped_number_mismatch"

    def test_no_number_and_no_title_skips(self, db, tmp_path):
        report = do_import(db, tmp_path, {7: b"nothing relevant\n" + BODY})
        assert entry(report, 7)["outcome"] == "skipped_number_mismatch"


FALLBACK_FLAG = "text decoded with fallback encoding: check the original"
NUL_FLAG = "text normalised: NUL bytes removed"
HEAD7 = b"Request for Comments: 7\n\n"


class TestFallbackEncodings:
    def test_cp1252_text_is_decoded_flagged_and_hashed_from_the_original_bytes(self, db, tmp_path):
        raw = HEAD7 + b"A \x93quoted\x94 word and a dash \x96 here\n"
        report = do_import(db, tmp_path, {7: raw})
        e = entry(report, 7)
        assert e["outcome"] == "imported" and FALLBACK_FLAG in e["notes"]
        row = doc(db, 7)
        assert "\u201cquoted\u201d" in row["content_text"] and "\u2013" in row["content_text"]
        assert row["source_file_sha256"] == hashlib.sha256(raw).hexdigest()
        meta = json.loads(row["metadata_json"])
        assert FALLBACK_FLAG in meta["import_flags"] and meta["decoded_with"] == "cp1252"

    def test_bytes_undefined_in_cp1252_fall_back_to_latin1(self, db, tmp_path):
        raw = HEAD7 + b"odd byte \x81 and \xe9\n"
        report = do_import(db, tmp_path, {7: raw})
        assert entry(report, 7)["outcome"] == "imported"
        row = doc(db, 7)
        assert "\x81" in row["content_text"] and "\u00e9" in row["content_text"]
        assert json.loads(row["metadata_json"])["decoded_with"] == "latin-1"

    def test_valid_utf8_is_not_flagged(self, db, tmp_path):
        report = do_import(db, tmp_path, {7: HEAD7 + "caf\u00e9\n".encode()})
        assert FALLBACK_FLAG not in entry(report, 7).get("notes", [])
        assert "decoded_with" not in json.loads(doc(db, 7)["metadata_json"])

    def test_page_map_and_quotes_use_the_decoded_text(self, db, tmp_path):
        page = lambda n: f"Request for Comments: 7\n\n\u201cx\u201d text\n\nWriter   [Page {n}]\n"
        raw = (page(1).replace("\u201c", "\x93").replace("\u201d", "\x94").encode("latin-1")
               + b"\f" + b"more\n\nWriter   [Page 2]\n")
        report = do_import(db, tmp_path, {7: raw})
        assert entry(report, 7)["outcome"] == "imported"
        from toolkit.rfclib.pages import page_map_status
        assert page_map_status(db, doc(db, 7)["document_id"]).status == "page_map"


class TestNulBytes:
    def test_padding_nuls_are_removed_flagged_and_the_original_hash_kept(self, db, tmp_path):
        raw = HEAD7 + b"line one\n\x0c" + b"\x00\x00\x00" + b"line two\n\x00"
        report = do_import(db, tmp_path, {7: raw})
        e = entry(report, 7)
        assert e["outcome"] == "imported" and NUL_FLAG in e["notes"]
        row = doc(db, 7)
        assert "\x00" not in row["content_text"] and "line twoline" not in row["content_text"]
        assert row["content_text"] == (HEAD7 + b"line one\n\x0cline two\n").decode()
        assert row["source_file_sha256"] == hashlib.sha256(raw).hexdigest()
        assert NUL_FLAG in json.loads(row["metadata_json"])["import_flags"]

    def test_nuls_and_a_fallback_encoding_give_both_flags(self, db, tmp_path):
        report = do_import(db, tmp_path, {7: HEAD7 + b"\x93x\x94\x00\x00\n"})
        assert {FALLBACK_FLAG, NUL_FLAG} <= set(entry(report, 7)["notes"])

    def test_text_that_is_mostly_nuls_is_not_padding_and_is_skipped(self, db, tmp_path):
        raw = ("Request for Comments: 7\n" * 4).encode("utf-16-le")  # every other byte is NUL
        report = do_import(db, tmp_path, {7: raw})
        assert entry(report, 7)["outcome"] == "skipped_garbled" and "NUL" in entry(report, 7)["reason"]

    def test_only_nuls_is_empty_and_skipped(self, db, tmp_path):
        assert entry(do_import(db, tmp_path, {7: b"\x00" * 50}), 7)["outcome"] == "skipped_garbled"


