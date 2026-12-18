"""Partial-date precision helpers. Moved from tests/unit/test_date_precision.py and test_date_eligibility_rule.py."""

from __future__ import annotations

import pytest
from datetime import date

from toolkit.rfclib.dates import DatePrecision, earliest_possible_date, extract_dates, latest_possible_date, parse_partial_date


class TestPrecisionHelpers:
    def test_latest_possible_date(self):
        assert latest_possible_date(date(2006, 1, 1), DatePrecision.YEAR) == date(2006, 12, 31)
        assert latest_possible_date(date(2004, 2, 1), DatePrecision.MONTH) == date(2004, 2, 29)
        assert latest_possible_date(date(2001, 3, 1), DatePrecision.DAY) == date(2001, 3, 1)

    @pytest.mark.parametrize("text,value,precision", [
        ("Published in Proceedings of ISWC 1998, October 12, 1998", date(1998, 10, 12), "day"),
        ("Version 1.2, Release Date: March 1, 2001", date(2001, 3, 1), "day"),
        ("Published: 2001-03", date(2001, 3, 1), "month"),
        ("Posted March 2001", date(2001, 3, 1), "month"),
        ("Copyright 1999-2006", date(2006, 1, 1), "year"),
    ])
    def test_extract(self, text, value, precision):
        found = extract_dates(text)
        assert [(p.value, p.precision.value) for p in found] == [(value, precision)]

    def test_bare_year_without_marker_is_not_a_date(self):
        assert extract_dates("Proceedings of ISWC 1998") == []

    def test_copyright_range_uses_latest_year_and_says_so(self):
        (p,) = extract_dates("Copyright 1999-2006")
        assert "1999-2006" in p.note


def test_partial_dates_keep_their_precision():
    assert parse_partial_date("2008-03").precision == DatePrecision.MONTH
    assert parse_partial_date("2008-03").value == date(2008, 3, 1)
    assert parse_partial_date("1998").precision == DatePrecision.YEAR
    assert parse_partial_date("2008-03-05").precision == DatePrecision.DAY
    assert parse_partial_date("2008-13") is None and parse_partial_date("March") is None
