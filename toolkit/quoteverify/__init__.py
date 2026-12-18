"""Quote verification: exact (SHA-256 + offsets) and tolerant matching of quotations against a reference text."""

from toolkit.quoteverify.matching import ReferenceText, Span, normalise_quote, tolerance_diff
from toolkit.quoteverify.quotes import (TRUNCATION_MARKER, DisplayQuote, QuoteCheck, VerbatimQuote, sha256_text,
                                        truncate_quote, verify_quote)

__all__ = ["ReferenceText", "Span", "normalise_quote", "tolerance_diff", "TRUNCATION_MARKER", "DisplayQuote",
           "QuoteCheck", "VerbatimQuote", "sha256_text", "truncate_quote", "verify_quote"]
