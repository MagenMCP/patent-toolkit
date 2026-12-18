"""Step C2: querying the library index. BM25 scoring identical to contest search."""

from __future__ import annotations

from datetime import date

import pytest

from toolkit.common.config import get_config
from toolkit.rfclib.index import LibraryIndexError
from toolkit.rfclib.rfc_import import import_rfc_mirror
from toolkit.rfclib.search import LibrarySearcher
from toolkit.rfclib.tokenizer import LuceneBM25, tokenize
from toolkit.rfclib.tokenizer import BM25Parameters
from tests.toolkit.rfclib.test_phase42_b2_importer_fixes import doc, make_mirror

TEXTS = {
    1: "tls session resumption ticket ticket server state",
    2: "session ticket encrypted by the server key",
    3: "resumption of a session without server state, resumption again",
    4: "unrelated text about routing tables",
    5: "ticket " * 40 + "padding words " * 200,
}


@pytest.fixture
def lib(db, tmp_path):
    files = {n: f"Request for Comments: {n}\n\n{t}\n".encode() for n, t in TEXTS.items()}
    titles = {n: f"Synthetic Title Number {n}" for n in TEXTS}
    mirror = make_mirror(tmp_path / "m", files, titles)
    import_rfc_mirror(db, mirror, report_dir=tmp_path / "r")
    return db


def searcher(db, **cfg):
    return LibrarySearcher(db, BM25Parameters(**get_config().search.bm25.model_dump(
        include={"k1", "b", "epsilon"})), get_config().library.model_copy(update=cfg))


def contest_scores(db, query):
    """What contest search computes for the same documents: LuceneBM25 over 'title text'."""
    rows = sorted(db.query("SELECT document_id, title, content_text FROM documents WHERE origin = 'library'"),
                  key=lambda r: r["document_id"])
    index = LuceneBM25([tokenize(f"{r['title'] or ''} {r['content_text'] or ''}") for r in rows],
                       k1=1.2, b=0.75, epsilon=0.25)
    scores = index.get_scores(tokenize(query))
    return {r["document_id"]: float(s) for r, s in zip(rows, scores)}


class TestIdenticalScoring:
    @pytest.mark.parametrize("query", [
        "session ticket", "resumption", "ticket ticket session", "(session) OR (resumption)",
        "nonexistentterm session", "the server state", "synthetic title number 3"])
    def test_scores_equal_the_contest_bm25_scores(self, lib, query):
        want = contest_scores(lib, query)
        hits = searcher(lib).search(query, cutoff=None, limit=100).hits
        assert hits, query
        for h in hits:
            assert h.score == pytest.approx(want[h.document_id], rel=1e-12, abs=0), (query, h.source_identifier)
        # a document is a hit exactly when it contains a query term (as in contest search)
        have_term = {d for d, s in want.items() if s != 0.0 or False}
        assert {h.document_id for h in hits} >= have_term

    def test_hits_are_ordered_by_score_then_identifier(self, lib):
        hits = searcher(lib).search("session ticket", cutoff=None, limit=100).hits
        keys = [(-h.score, h.source_identifier) for h in hits]
        assert keys == sorted(keys)

    def test_limit_cuts_after_ordering(self, lib):
        full = searcher(lib).search("session ticket", cutoff=None, limit=100).hits
        top2 = searcher(lib).search("session ticket", cutoff=None, limit=2).hits
        assert [h.document_id for h in top2] == [h.document_id for h in full[:2]]

    def test_documents_without_a_query_term_are_not_hits_and_unknown_terms_give_nothing(self, lib):
        ids = {h.source_identifier for h in searcher(lib).search("routing", cutoff=None, limit=10).hits}
        assert ids == {"RFC 4"}
        assert searcher(lib).search("zzzzunknown", cutoff=None, limit=10).hits == []
        assert searcher(lib).search("   ", cutoff=None, limit=10).hits == []

    def test_a_hit_carries_what_search_results_need(self, lib):
        h = searcher(lib).search("routing", cutoff=None, limit=10).hits[0]
        assert h.title == "Synthetic Title Number 4" and "routing" in h.content_text and h.source_id


class TestCutoff:
    def avail(self, db, n, date_text):
        db.execute("UPDATE document_availability SET date_text = ? WHERE document_id = ?",
                   (date_text, doc(db, n)["document_id"]))

    def test_documents_wholly_after_the_cutoff_are_not_searched_and_counted(self, lib):
        self.avail(lib, 1, "2009-01")      # after the cutoff 2008-04-15
        self.avail(lib, 2, "2008-04")      # the cutoff's month: the exact day may be before it
        self.avail(lib, 3, "2008-03")
        self.avail(lib, 4, "2012")         # year precision, after
        lib.execute("DELETE FROM document_availability WHERE document_id = ?", (doc(lib, 5)["document_id"],))
        out = searcher(lib).search("session ticket routing", cutoff=date(2008, 4, 15), limit=100)
        ids = {h.source_identifier for h in out.hits}
        assert "RFC 1" not in ids and "RFC 4" not in ids
        assert {"RFC 2", "RFC 3", "RFC 5"} <= ids  # same month, earlier month, and no date at all stay
        assert out.excluded_after_cutoff == 2

    def test_without_a_cutoff_nothing_is_excluded(self, lib):
        self.avail(lib, 1, "2030-01")
        out = searcher(lib).search("session", cutoff=None, limit=100)
        assert "RFC 1" in {h.source_identifier for h in out.hits} and out.excluded_after_cutoff == 0

    def test_the_filter_can_be_switched_off(self, lib):
        self.avail(lib, 1, "2030-01")
        out = searcher(lib, exclude_after_cutoff=False).search("session", cutoff=date(2008, 4, 1), limit=100)
        assert "RFC 1" in {h.source_identifier for h in out.hits}

    def test_unreadable_availability_keeps_the_document(self, lib):
        lib.execute("UPDATE document_availability SET date_text = 'garbled' WHERE document_id = ?",
                    (doc(lib, 1)["document_id"],))
        out = searcher(lib).search("session", cutoff=date(2008, 4, 1), limit=100)
        assert "RFC 1" in {h.source_identifier for h in out.hits}


class TestFailClosed:
    def test_no_library_means_no_hits(self, db):
        assert searcher(db).search("session", cutoff=None, limit=10).hits == []

    def test_a_stale_index_refuses(self, lib):
        lib.execute("DELETE FROM lib_docs WHERE document_id = ?", (doc(lib, 2)["document_id"],))
        with pytest.raises(LibraryIndexError):
            searcher(lib).search("session", cutoff=None, limit=10)

    def test_search_does_not_write(self, lib):
        before = lib.query_one("SELECT COUNT(*) AS n FROM contest_documents")["n"]
        searcher(lib).search("session", cutoff=None, limit=10)
        assert lib.query_one("SELECT COUNT(*) AS n FROM contest_documents")["n"] == before

    def test_a_month_that_starts_on_the_cutoff_day_cannot_be_before_it(self, lib):
        lib.execute("UPDATE document_availability SET date_text = '2008-04' WHERE document_id = ?",
                    (doc(lib, 2)["document_id"],))
        out = searcher(lib).search("session ticket", cutoff=date(2008, 4, 1), limit=100)
        assert "RFC 2" not in {h.source_identifier for h in out.hits}
