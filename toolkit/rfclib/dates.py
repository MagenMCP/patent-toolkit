"""
Date precision for prior-art verification.

A date found in a document may be only a year ("Copyright 1999-2006") or a month
("March 2001"). It is never completed to a day. Instead the precision is recorded
and eligibility is decided on the LATEST possible date the evidence allows:

    a document qualifies only if its latest possible date is strictly before the cutoff.

`value` of a ParsedDate is the first day of the stated period (a placeholder with
the precision attached, not a claim about the actual day).
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Optional


class DatePrecision(str, Enum):
    YEAR = "year"
    MONTH = "month"
    DAY = "day"


def latest_possible_date(value: date, precision: DatePrecision) -> date:
    """Last day the evidence allows: 2006 -> 2006-12-31, 2001-03 -> 2001-03-31."""
    if precision == DatePrecision.YEAR:
        return date(value.year, 12, 31)
    if precision == DatePrecision.MONTH:
        return date(value.year, value.month, calendar.monthrange(value.year, value.month)[1])
    return value


def earliest_possible_date(value: date, precision: DatePrecision) -> date:
    if precision == DatePrecision.YEAR:
        return date(value.year, 1, 1)
    if precision == DatePrecision.MONTH:
        return date(value.year, value.month, 1)
    return value


@dataclass(frozen=True)
class ParsedDate:
    value: date  # first day of the stated period
    precision: DatePrecision
    text: str  # the matched text, verbatim
    note: Optional[str] = None
    # First day of the FIRST year of a year range ("1999-2006" -> 1999-01-01); None for a single date.
    range_start: Optional[date] = None


_MONTH_NUMBERS = {
    name: i for i, names in enumerate(
        [("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"),
         ("may",), ("june", "jun"), ("july", "jul"), ("august", "aug"),
         ("september", "sep", "sept"), ("october", "oct"), ("november", "nov"),
         ("december", "dec")], start=1) for name in names
}
_MONTH = "|".join(sorted(_MONTH_NUMBERS, key=len, reverse=True))

_ISO_DAY = re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d-])")
_ISO_MONTH = re.compile(r"(?<![\d-])(\d{4})-(\d{2})(?![\d-])")
_MDY = re.compile(rf"\b({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.IGNORECASE)
_DMY = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH})\.?,?\s+(\d{{4}})\b", re.IGNORECASE)
_MY = re.compile(rf"\b({_MONTH})\.?,?\s+(\d{{4}})\b", re.IGNORECASE)
# A bare year counts only after a marker that says it is a publication/copyright year.
# Copyright markers in any combination and order: "Copyright", "(c)", "\u00a9", optional colon:
# "Copyright (c) 2001", "Copyright \u00a9 2001", "Copyright: 2001", "(c) 2001", "\u00a9 2001".
_COPYRIGHT_MARKER_PATTERN = r"(?:copyright|\(c\)|\u00a9)(?:\s*:?\s*(?:copyright|\(c\)|\u00a9))*\s*:?\s*"
_PUBLISHED_MARKER_PATTERN = r"\b(?:published|publication date|dated?)\s*:?\s*"
# One stated date inside a year list or range: YYYY, YYYY-MM, YYYY/MM, YYYY-MM-DD, YYYY/MM/DD.
_ITEM = r"\d{4}(?:[-/]\d{2}(?:[-/]\d{2})?)?(?!\d)"
_RANGE_SEP = r"\s*[-\u2013\u2014,]\s*"
_ITEM_RE = re.compile(r"(\d{4})(?:[-/](\d{2})(?:[-/](\d{2}))?)?(?!\d)")
_COPYRIGHT_SINGLE = re.compile(rf"{_COPYRIGHT_MARKER_PATTERN}(\d{{4}})(?!\d)", re.IGNORECASE)
_COPYRIGHT_RANGE = re.compile(rf"{_COPYRIGHT_MARKER_PATTERN}{_ITEM}(?:{_RANGE_SEP}{_ITEM})+", re.IGNORECASE)
_PUBLISHED_SINGLE = re.compile(rf"{_PUBLISHED_MARKER_PATTERN}(\d{{4}})(?!\d)", re.IGNORECASE)
_PUBLISHED_RANGE = re.compile(rf"{_PUBLISHED_MARKER_PATTERN}{_ITEM}(?:{_RANGE_SEP}{_ITEM})+", re.IGNORECASE)


def _day(y: int, m: int, d: int, text: str) -> Optional[ParsedDate]:
    try:
        return ParsedDate(date(y, m, d), DatePrecision.DAY, text)
    except ValueError:
        return None


def _month(y: int, m: int, text: str) -> Optional[ParsedDate]:
    try:
        return ParsedDate(date(y, m, 1), DatePrecision.MONTH, text)
    except ValueError:
        return None


def extract_dates(text: Optional[str]) -> list[ParsedDate]:
    """All dates stated in `text`, most specific form first, each with its precision.

    A span already read as a full date is not read again as a month or year.
    """
    if not text:
        return []
    found: list[ParsedDate] = []
    rest = text

    def take(pattern: re.Pattern, build) -> None:
        nonlocal rest
        for m in pattern.finditer(rest):
            parsed = build(m)
            if parsed:
                found.append(parsed)
        rest = pattern.sub(" ", rest)

    # Ranges first, so the first year of "Copyright 1999\u20132006-03-02" is never read on its own.
    take(_COPYRIGHT_RANGE, lambda m: _range_date(m[0]))
    take(_PUBLISHED_RANGE, lambda m: _range_date(m[0]))
    take(_ISO_DAY, lambda m: _day(int(m[1]), int(m[2]), int(m[3]), m[0]))
    take(_MDY, lambda m: _day(int(m[3]), _MONTH_NUMBERS[m[1].lower()], int(m[2]), m[0]))
    take(_DMY, lambda m: _day(int(m[3]), _MONTH_NUMBERS[m[2].lower()], int(m[1]), m[0]))
    take(_ISO_MONTH, lambda m: _month(int(m[1]), int(m[2]), m[0]))
    take(_MY, lambda m: _month(int(m[2]), _MONTH_NUMBERS[m[1].lower()], m[0]))
    take(_COPYRIGHT_SINGLE, lambda m: _year(int(m[1]), m[0]))
    take(_PUBLISHED_SINGLE, lambda m: _year(int(m[1]), m[0]))
    return found


def _year(year: int, text: str) -> Optional[ParsedDate]:
    try:
        return ParsedDate(date(year, 1, 1), DatePrecision.YEAR, text)
    except ValueError:
        return None


def _range_date(text: str) -> Optional[ParsedDate]:
    """A list or range of stated dates ("1999-2006", "1999\u20132006-03-02", "1999-2006/03").

    The latest possible date among the items decides, with the precision of that item (an explicit
    endpoint "2006-03-02" is a day, not the year 2006). The first year is kept as `range_start`;
    it can never make the document qualify on its own.
    """
    items = []
    for m in _ITEM_RE.finditer(re.sub(_COPYRIGHT_MARKER_PATTERN + "|" + _PUBLISHED_MARKER_PATTERN, "", text,
                                      count=1, flags=re.IGNORECASE)):
        year, month, day = int(m[1]), m[2], m[3]
        try:
            if day:
                items.append((date(year, int(month), int(day)), DatePrecision.DAY))
            elif month:
                items.append((date(year, int(month), 1), DatePrecision.MONTH))
            else:
                items.append((date(year, 1, 1), DatePrecision.YEAR))
        except ValueError:
            return None  # an impossible date inside the range: not read at all (fail closed)
    if not items:
        return None
    value, precision = max(items, key=lambda it: latest_possible_date(*it))
    first_year = min(v.year for v, _ in items)
    if len(items) == 1:
        return ParsedDate(value, precision, text)
    if all(p == DatePrecision.YEAR for _, p in items):
        note = f"year range {first_year}-{value.year}; latest year used"
    else:
        note = (f"range from {first_year} to {latest_possible_date(value, precision).isoformat()}; "
                "the explicit endpoint is the latest possible date")
    return ParsedDate(value, precision, text, note, date(first_year, 1, 1))


_MARKER_RE = re.compile(_COPYRIGHT_MARKER_PATTERN, re.IGNORECASE)
_AFTER_MARKER_YEARS = re.compile(rf"{_ITEM}(?:{_RANGE_SEP}{_ITEM})*")


def extract_copyright_dates(text: Optional[str]) -> list[ParsedDate]:
    """Only dates stated directly in a copyright notice, in any format ("Copyright 2001-01-01",
    "(c) March 2001", "\u00a9 2001", "Copyright (c) 2001", "Copyright: 2001", "Copyright 1999-2006");
    used on document bodies, where other dates (references, examples) must not be read as the
    document's own date."""
    text = text or ""
    found: list[ParsedDate] = []
    for marker in _MARKER_RE.finditer(text):
        segment = text[marker.end():marker.end() + 60]
        numeric = _AFTER_MARKER_YEARS.match(segment)
        if numeric:
            parsed = _range_date(marker[0] + numeric[0])
            if parsed:
                found.append(parsed)
            continue
        for d in extract_dates(segment):
            if segment.startswith(d.text):  # the date must start right at the marker
                found.append(d)
    return found


_PARTIAL = re.compile(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?$")


def parse_partial_date(text: Optional[str]) -> Optional[ParsedDate]:
    """Read "YYYY", "YYYY-MM" or "YYYY-MM-DD" with its precision; never completed. None if invalid."""
    m = _PARTIAL.match((text or "").strip())
    if not m:
        return None
    year, month, day = int(m[1]), m[2], m[3]
    try:
        if day:
            return ParsedDate(date(year, int(month), int(day)), DatePrecision.DAY, m[0])
        if month:
            return ParsedDate(date(year, int(month), 1), DatePrecision.MONTH, m[0])
        return ParsedDate(date(year, 1, 1), DatePrecision.YEAR, m[0])
    except ValueError:
        return None
