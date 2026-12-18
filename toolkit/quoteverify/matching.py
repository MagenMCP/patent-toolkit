"""Quote matching: tolerant of whitespace, line-break hyphenation and quote/apostrophe styles, and of nothing else.

A quote is FOUND only if, after those three normalisations, it is a substring of the reference text. Case, dashes,
OCR errors, dropped or changed words are all differences. Positions are returned in the ORIGINAL text so that a
found quote can be located (column and line, paragraph).
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

_QUOTE_TABLE = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'", "\u02bc": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u00ab": '"', "\u00bb": '"', "\u2033": '"',
})
_SYMBOLS = re.compile(r"[\u00ae\u2122\u2120]|\((?:R|TM|SM)\)", re.IGNORECASE)  # (R) is how a scan's text layer gives (r)
_MARGIN_NUMBER = re.compile(r"(?<!\S)(\d{1,2})(?!\S)")  # a number standing alone between spaces or line ends
_HYPHENS = "-\u00ad\u2010\u2011"
_HYPHEN_BREAK = re.compile(r"(?<=[A-Za-z])-[ \t]*\r?\n[ \t]*(?=[A-Za-z])")


@dataclass(frozen=True)
class Span:
    start: int  # in the original text
    end: int  # exclusive


def _normalise(text: str, drop_hyphen: bool) -> tuple[str, list[int]]:
    """Normalised text and, for each of its characters, the index of the original character."""
    dropped: set[int] = set()
    for m in _HYPHEN_BREAK.finditer(text):
        first = m.start() if drop_hyphen else m.start() + 1  # keep the hyphen of a real compound ("non-volatile")
        dropped.update(range(first, m.end()))
    out: list[str] = []
    idx: list[int] = []
    pending_space = False
    for i, ch in enumerate(text):
        if i in dropped or ch == "\u00ad":  # a soft hyphen is hyphenation too
            continue
        if ch.isspace():
            pending_space = bool(out)
            continue
        if pending_space:
            out.append(" ")
            idx.append(i)
            pending_space = False
        out.append(ch.translate(_QUOTE_TABLE))
        idx.append(i)
    return "".join(out), idx


def _loose(text: str) -> tuple[str, list[int]]:
    """OCR-tolerant form: lower case, no whitespace, no hyphens, no (R)/(TM)/(r) symbols, quote styles unified and no
    stray margin line numbers (5, 10, ... 70 standing alone). Nothing else is dropped or changed. Returns the form
    and, for each of its characters, the index of the original character."""
    dropped: set[int] = set()
    for m in _SYMBOLS.finditer(text):
        dropped.update(range(m.start(), m.end()))
    for m in _MARGIN_NUMBER.finditer(text):
        if int(m.group(1)) % 5 == 0 and 5 <= int(m.group(1)) <= 70:
            dropped.update(range(m.start(), m.end()))
    out: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(text):
        if i in dropped or ch.isspace() or ch in _HYPHENS:
            continue
        out.append(ch.translate(_QUOTE_TABLE).lower())
        idx.append(i)
    return "".join(out), idx


def tolerance_diff(quote: str, passage: str, max_diffs: int = 4) -> str:
    """Short word diff between the chart's quote and the reference passage it was matched to."""
    a, b = quote.split(), passage.split()
    diffs = [f"chart {' '.join(a[i1:i2])!r} / reference {' '.join(b[j1:j2])!r}"
             for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
             if tag != "equal"]
    if not diffs:
        return "only spacing, hyphens or symbols differ"
    more = f" (+{len(diffs) - max_diffs} more)" if len(diffs) > max_diffs else ""
    return "; ".join(diffs[:max_diffs]) + more


def normalise_quote(quote: str) -> str:
    return _normalise(quote, drop_hyphen=False)[0]


class ReferenceText:
    """A reference text prepared once for many quote searches."""

    def __init__(self, text: str):
        self.text = text
        self._variants = [_normalise(text, drop_hyphen=True), _normalise(text, drop_hyphen=False)]
        self._loose_cache: tuple[str, list[int]] | None = None

    def find(self, quote: str) -> list[Span]:
        wanted = normalise_quote(quote)
        if not wanted:
            return []
        spans: dict[tuple[int, int], Span] = {}
        for norm, idx in self._variants:
            pos = norm.find(wanted)
            while pos != -1:
                start = idx[pos]
                end = idx[pos + len(wanted) - 1] + 1
                spans[(start, end)] = Span(start, end)
                pos = norm.find(wanted, pos + 1)
        return sorted(spans.values(), key=lambda s: s.start)

    def find_tolerant(self, quote: str) -> list[Span]:
        """The second tier: matches that differ from the quote only in case, spacing, line-break splits (with or
        without a hyphen), hyphens, quote styles, (R)/(TM) symbols and stray margin line numbers."""
        if self._loose_cache is None:
            self._loose_cache = _loose(self.text)
        norm, idx = self._loose_cache
        wanted = _loose(quote)[0]
        if len(wanted) < 8:  # too short to mean anything once spacing and case are ignored
            return []
        spans = []
        pos = norm.find(wanted)
        while pos != -1:
            spans.append(Span(idx[pos], idx[pos + len(wanted) - 1] + 1))
            pos = norm.find(wanted, pos + 1)
        return spans

    def hint(self, quote: str, max_diffs: int = 3) -> str:
        """For a quote that is NOT FOUND: where its beginning or end occurs and the words that differ there.
        Diagnostic only; it never changes a result."""
        wanted = normalise_quote(quote)
        if len(wanted) < 20:
            return ""
        for norm, _ in self._variants:
            for anchor, from_start in ((wanted[:25], True), (wanted[-25:], False)):
                pos = norm.find(anchor)
                if pos == -1:
                    continue
                if from_start:
                    window = norm[pos: pos + len(wanted) + 15]
                else:
                    window = norm[max(0, pos + len(anchor) - len(wanted) - 15): pos + len(anchor)]
                a, b = wanted.split(), window.split()
                diffs = []
                for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                    if tag != "equal":
                        diffs.append(f"chart {' '.join(a[i1:i2])!r} / reference {' '.join(b[j1:j2])!r}")
                if diffs:
                    return "closest passage differs: " + "; ".join(diffs[:max_diffs])
        return ""
