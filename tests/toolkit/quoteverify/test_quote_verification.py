"""Quote verification (exact, SHA-256 + offsets) and truncation. Moved from tests/unit/test_quote_verification.py."""

from __future__ import annotations

from toolkit.quoteverify.quotes import TRUNCATION_MARKER, VerbatimQuote, sha256_text, truncate_quote, verify_quote

import pytest


@pytest.fixture(scope="module")
def synthetic_docs():
    """Two tiny documents (replaces the PATROLL synthetic contest fixtures; same shape)."""
    return {
        "D1": {"doc_id": "D1", "text": "A session ticket is encrypted by the server.\nThe client stores the ticket in "
                                       "a non-volatile memory.\nThe beacon frame carries a sequence number."},
        "D2": {"doc_id": "D2", "text": "Resumption needs no full handshake. The server decrypts the ticket and "
                                       "resumes the session."},
    }


@pytest.fixture(scope="module")
def answer_key():
    return {"limitation_evidence": [
        {"limitation_label": "L1", "doc_id": "D1", "exact_quote": "The client stores the ticket in a non-volatile memory."},
        {"limitation_label": "L2", "doc_id": "D2", "exact_quote": "The server decrypts the ticket and resumes the session."},
    ]}


def locate(text, quote):
    start = text.index(quote)
    return start, start + len(quote)


class TestVerifyQuote:
    def test_every_answer_key_quote_verifies(self, synthetic_docs, answer_key):
        items = answer_key["limitation_evidence"]
        assert items
        for item in items:
            text = synthetic_docs[item["doc_id"]]["text"]
            start, end = locate(text, item["exact_quote"])
            check = verify_quote(text, sha256_text(text), item["exact_quote"], start, end)
            assert check.verified, (item["limitation_label"], item["doc_id"], check.reason)

    def test_one_character_change_fails(self, synthetic_docs, answer_key):
        for item in answer_key["limitation_evidence"]:
            text = synthetic_docs[item["doc_id"]]["text"]
            quote = item["exact_quote"]
            start, end = locate(text, quote)
            altered = quote[:-1] + ("X" if quote[-1] != "X" else "Y")
            assert not verify_quote(text, sha256_text(text), altered, start, end).verified
            # case change and whitespace change also fail: no folding
            assert not verify_quote(text, sha256_text(text), quote.swapcase(), start, end).verified

    def test_wrong_offsets_fail(self, synthetic_docs, answer_key):
        item = answer_key["limitation_evidence"][0]
        text = synthetic_docs[item["doc_id"]]["text"]
        start, end = locate(text, item["exact_quote"])
        assert not verify_quote(text, sha256_text(text), item["exact_quote"], start + 1, end + 1).verified

    def test_changed_document_hash_fails_even_if_quote_still_matches(self, synthetic_docs, answer_key):
        item = answer_key["limitation_evidence"][0]
        text = synthetic_docs[item["doc_id"]]["text"]
        start, end = locate(text, item["exact_quote"])
        recorded = sha256_text(text)
        edited = text + "\nAn unrelated trailing edit."   # quote and offsets still match
        assert edited[start:end] == item["exact_quote"]
        check = verify_quote(edited, recorded, item["exact_quote"], start, end)
        assert not check.verified and "changed" in check.reason

    @pytest.mark.parametrize("args", [
        (None, "h", "q", 0, 1),            # no document
        ("text", None, "text", 0, 4),      # no recorded hash
        ("text", sha256_text("text"), "text", None, 4),
        ("text", sha256_text("text"), "text", 2, 2),
        ("text", sha256_text("text"), "text", 0, 99),
    ])
    def test_missing_or_invalid_inputs_never_verify(self, args):
        assert not verify_quote(*args).verified


class TestTruncation:
    def test_short_quote_is_not_flagged(self):
        d = truncate_quote("short", 200)
        assert (d.text, d.truncated, d.full_length) == ("short", False, 5)

    def test_long_quote_is_flagged_and_marked(self):
        quote = "x" * 500
        d = truncate_quote(quote, 200)
        assert d.truncated is True and d.full_length == 500
        assert d.text.startswith("x" * 200)
        assert "TRUNCATED" in d.text and "200 of 500" in d.text

    def test_truncation_is_exactly_at_the_limit(self):
        assert truncate_quote("y" * 200, 200).truncated is False
        assert truncate_quote("y" * 201, 200).truncated is True
