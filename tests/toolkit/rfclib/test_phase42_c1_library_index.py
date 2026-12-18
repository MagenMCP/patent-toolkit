"""Step C1: the library-wide inverted index, built at import (same tokenizer as contest search), incremental."""

from __future__ import annotations

from collections import Counter

import pytest
from typer.testing import CliRunner

from toolkit.rfclib.index import (
    LibraryIndexError, TOKENIZER_VERSION, check_index_current, reindex_library)
from toolkit.rfclib.rfc_import import import_rfc_mirror
from toolkit.rfclib.tokenizer import tokenize
from tests.toolkit.rfclib.test_phase42_b2_importer_fixes import doc, make_mirror

HEAD = "Request for Comments: {n}\n\n"


def text(n, body):
    return (HEAD.format(n=n) + body).encode()


def postings(db, identifier):
    d = doc(db, int(identifier.split()[1]))
    return {r["term"]: r["tf"] for r in db.query(
        "SELECT t.term, p.tf FROM lib_postings p JOIN lib_terms t USING (term_id) "
        "JOIN lib_docs l USING (doc_no) WHERE l.document_id = ?", (d["document_id"],))}


@pytest.fixture
def mirror(tmp_path):
    return make_mirror(tmp_path / "m", {
        1: text(1, "alpha beta beta (gamma) Diffie-Hellman 802.15.4\n"),
        2: text(2, "beta delta delta delta\n"),
        3: text(3, "gamma epsilon\n")}, {1: "Alpha Protocol", 2: "Delta Protocol", 3: "Gamma Epsilon Protocol"})


def run(db, mirror, tmp_path):
    return import_rfc_mirror(db, mirror, report_dir=tmp_path / "r")


class TestBuild:
    def test_postings_are_the_contest_tokenization_of_title_and_text(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        d = doc(db, 1)
        expected = Counter(tokenize(f"{d['title']} {d['content_text']}"))
        assert postings(db, "RFC 1") == dict(expected)
        assert "diffie-hellman" in expected and "802.15.4" in expected and "(gamma)" not in expected
        length = db.query_one("SELECT length FROM lib_docs WHERE document_id = ?", (d["document_id"],))["length"]
        assert length == len(tokenize(f"{d['title']} {d['content_text']}"))

    def test_every_library_document_is_indexed_and_the_library_row_says_so(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        assert db.query_one("SELECT COUNT(*) AS n FROM lib_docs")["n"] == 3
        lib = db.query_one("SELECT * FROM libraries WHERE name = 'rfc'")
        assert lib["doc_count"] == 3 and lib["indexed_doc_count"] == 3
        assert lib["tokenizer_version"] == TOKENIZER_VERSION and lib["mirror_index_sha256"]
        check_index_current(db)  # does not raise

    def test_terms_are_stored_once(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        n_terms = db.query_one("SELECT COUNT(*) AS n FROM lib_terms")["n"]
        n_distinct = db.query_one("SELECT COUNT(DISTINCT term) AS n FROM lib_terms")["n"]
        assert n_terms == n_distinct > 5

    def test_a_search_term_shared_by_two_documents_has_two_postings(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        n = db.query_one("SELECT COUNT(*) AS n FROM lib_postings p JOIN lib_terms t USING (term_id) "
                         "WHERE t.term = 'beta'")["n"]
        assert n == 2


class TestIncremental:
    def test_unchanged_files_are_not_reindexed(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        before = {r["document_id"]: r["doc_no"] for r in db.query("SELECT doc_no, document_id FROM lib_docs")}
        postings_before = db.query_one("SELECT COUNT(*) AS n FROM lib_postings")["n"]
        report = run(db, mirror, tmp_path)
        assert report.counts["unchanged"] == 3
        after = {r["document_id"]: r["doc_no"] for r in db.query("SELECT doc_no, document_id FROM lib_docs")}
        assert after == before and db.query_one("SELECT COUNT(*) AS n FROM lib_postings")["n"] == postings_before

    def test_a_changed_file_is_replaced_and_its_old_postings_are_removed(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        (mirror / "rfc2.txt").write_bytes(text(2, "beta zeta zeta\n"))
        report = run(db, mirror, tmp_path)
        assert report.counts["updated"] == 1 and report.counts["unchanged"] == 2
        assert postings(db, "RFC 2").get("zeta") == 2 and postings(db, "RFC 2")["delta"] == 1  # only the title's "Delta"
        orphans = db.query_one("SELECT COUNT(*) AS n FROM lib_postings WHERE doc_no NOT IN "
                               "(SELECT doc_no FROM lib_docs)")["n"]
        assert orphans == 0
        assert db.query_one("SELECT COUNT(*) AS n FROM lib_docs")["n"] == 3
        assert db.query_one("SELECT indexed_doc_count AS n FROM libraries")["n"] == 3

    def test_a_new_file_is_added_without_touching_the_others(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        before = db.query_one("SELECT MIN(doc_no) AS a, MAX(doc_no) AS b FROM lib_docs")
        make_mirror(mirror, {1: text(1, "alpha beta beta (gamma) Diffie-Hellman 802.15.4\n"),
                             2: text(2, "beta delta delta delta\n"), 3: text(3, "gamma epsilon\n"),
                             4: text(4, "omega\n")}, {1: "Alpha Protocol", 2: "Delta Protocol",
                                                     3: "Gamma Epsilon Protocol"})
        report = run(db, mirror, tmp_path)
        assert report.counts["imported"] == 1 and report.counts["unchanged"] == 3
        assert db.query_one("SELECT COUNT(*) AS n FROM lib_docs")["n"] == 4
        assert db.query_one("SELECT MIN(doc_no) AS a FROM lib_docs")["a"] == before["a"]

    def test_a_changed_index_title_reindexes_that_document(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        make_mirror(mirror, {1: text(1, "alpha beta beta (gamma) Diffie-Hellman 802.15.4\n"),
                             2: text(2, "beta delta delta delta\n"), 3: text(3, "gamma epsilon\n")},
                    {1: "Renamed Protocol", 2: "Delta Protocol", 3: "Gamma Epsilon Protocol"})
        report = run(db, mirror, tmp_path)
        assert report.counts["unchanged"] == 3
        assert "renamed" in postings(db, "RFC 1") and "alpha" in postings(db, "RFC 1")  # 'alpha' is in the text
        assert postings(db, "RFC 1")["protocol"] == 1


class TestStaleness:
    def test_a_library_document_without_postings_makes_the_index_stale(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        db.execute("DELETE FROM lib_docs WHERE document_id = ?", (doc(db, 2)["document_id"],))
        with pytest.raises(LibraryIndexError, match="reindex"):
            check_index_current(db)

    def test_another_tokenizer_version_makes_it_stale(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        db.execute("UPDATE libraries SET tokenizer_version = 'older'")
        with pytest.raises(LibraryIndexError, match="tokenizer"):
            check_index_current(db)

    def test_reindex_rebuilds_everything(self, db, mirror, tmp_path):
        run(db, mirror, tmp_path)
        want = postings(db, "RFC 1")
        db.execute("DELETE FROM lib_docs WHERE document_id = ?", (doc(db, 2)["document_id"],))
        db.execute("UPDATE libraries SET tokenizer_version = 'older'")
        assert reindex_library(db) == 3
        check_index_current(db)
        assert postings(db, "RFC 1") == want and db.query_one("SELECT COUNT(*) AS n FROM lib_docs")["n"] == 3

    def test_no_library_is_not_stale(self, db):
        check_index_current(db)


