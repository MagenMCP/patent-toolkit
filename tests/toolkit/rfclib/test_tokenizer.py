"""The single tokenizer and the non-negative IDF. Moved from tests/unit/test_bm25.py."""

from __future__ import annotations


class TestBM25NonNegativeIdf:
    def test_idf_is_never_negative(self):
        from toolkit.rfclib.tokenizer import LuceneBM25
        index = LuceneBM25([["a", "b"], ["a"], ["a", "c"]])
        assert all(v > 0 for v in index.idf.values())
        assert index.idf["a"] < index.idf["b"]  # rarer terms weigh more



class TestTokenizer:
    def test_edge_punctuation_is_stripped_internal_is_kept(self):
        from toolkit.rfclib.tokenizer import tokenize
        assert tokenize('The key, (Diffie-Hellman) frame. "802.15.4" -- done!') == [
            "the", "key", "diffie-hellman", "frame", "802.15.4", "done"]

    def test_punctuation_only_tokens_are_dropped_and_case_is_folded(self):
        from toolkit.rfclib.tokenizer import tokenize
        assert tokenize("A -- ... Gateway;") == ["a", "gateway"]

    def test_query_and_document_forms_agree(self):
        from toolkit.rfclib.tokenizer import tokenize
        assert tokenize("beacon frame.") == tokenize("(Beacon Frame)")
