"""
Quote verification (V3) and quote display helpers.

`verify_quote` is the ONLY place that decides whether a quotation is verified.
Nothing else may mark evidence as verified (EvidencePassage.verified is
read-only and changes only through EvidencePassage.verify_against, which calls
verify_quote).

A quote is verified only if BOTH hold:
  (a) the SHA-256 of the document's current stored text equals the hash
      recorded when the evidence was extracted, and
  (b) text[char_start:char_end] == quote, character for character.

There is no fuzzy matching, no whitespace folding, no case folding.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional

TRUNCATION_MARKER = " [... TRUNCATED: showing {shown} of {total} characters]"


def sha256_text(text: str) -> str:
    """SHA-256 (hex) of the document text as stored, encoded as UTF-8."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class QuoteCheck:
    verified: bool
    reason: str


def verify_quote(
    document_text: Optional[str],
    recorded_sha256: Optional[str],
    quote: str,
    char_start: Optional[int],
    char_end: Optional[int],
) -> QuoteCheck:
    """Decide whether `quote` is exactly text[char_start:char_end] of an unchanged document."""
    if document_text is None:
        return QuoteCheck(False, "document text not available")
    if not recorded_sha256:
        return QuoteCheck(False, "no document hash was recorded at extraction time")
    if sha256_text(document_text) != recorded_sha256:
        return QuoteCheck(False, "document text has changed since extraction (SHA-256 differs)")
    if char_start is None or char_end is None:
        return QuoteCheck(False, "no character offsets recorded")
    if not (0 <= char_start < char_end <= len(document_text)):
        return QuoteCheck(False, f"offsets {char_start}:{char_end} are outside the document")
    if document_text[char_start:char_end] != quote:
        return QuoteCheck(False, "text at the recorded offsets differs from the quotation")
    return QuoteCheck(True, "exact match at recorded offsets in unchanged document")


class VerbatimQuote(str):
    """A quotation that must reach a reader or an LLM byte for byte.

    Sanitizers must return it unchanged (S5): a quote is data, never rewritten.
    """


@dataclass(frozen=True)
class DisplayQuote:
    """A quotation prepared for display. `text` may be shortened; the full quote and
    its offsets stay on the evidence record."""
    text: str
    truncated: bool
    full_length: int

    def as_dict(self) -> dict:
        return {"quote": self.text, "truncated": self.truncated, "full_length": self.full_length}


def truncate_quote(quote: str, limit: int) -> DisplayQuote:
    """Shorten a quote for display with an explicit flag and a visible marker."""
    if limit <= 0:
        raise ValueError("limit must be positive")
    if len(quote) <= limit:
        return DisplayQuote(quote, False, len(quote))
    marker = TRUNCATION_MARKER.format(shown=limit, total=len(quote))
    return DisplayQuote(quote[:limit] + marker, True, len(quote))
