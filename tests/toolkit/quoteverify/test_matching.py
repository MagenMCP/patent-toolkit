"""Tolerant quote matching (whitespace, hyphenation, quote styles; OCR tier). Moved from tests/unit/test_chart_check.py."""

from __future__ import annotations

import pytest

from toolkit.quoteverify.matching import ReferenceText
from toolkit.quoteverify.matching import ReferenceText as _RT

OCR_TEXT = ("The mobile terminals may be configured to display QR code(R)\nto the remote control instead ofuse of the\n"
            "light emitters 31, 33. A con\nstituted system has a Suitable user interface and a\n30\nfirst device that is "
            "connected. Bluetooth\u00ae, WiFi.")


def test_matching_tolerances_and_nothing_else():
    ref = ReferenceText("The “server” can't  decrypt\nthe  ticket. A non-\nvolatile memory; key estab-\nlishment.")
    assert ref.find('The "server" can\'t decrypt the ticket.')  # quote styles + whitespace
    assert ref.find("non-volatile memory")  # a real hyphen kept
    assert ref.find("key establishment")  # line-break hyphenation
    assert not ref.find("the Ticket")  # case is a difference
    assert not ref.find("The server can't decrypt the ticket")  # a dropped quote mark
    assert not ref.find("key establishmen t")


@pytest.mark.parametrize("quote", [
    "display QR code\u00ae to the remote control instead of use of the light emitters 31, 33.",  # (R) vs ®, ofuse
    "A constituted system has a suitable user-interface",                                       # break w/o hyphen, case, hyphen
    "has a suitable user interface and a first device that is connected.",                      # stray margin number 30
    "Bluetooth(R), WiFi.",                                                                      # ® symbol styles
])
def test_tolerant_tier_matches(quote):
    ref = _RT(OCR_TEXT)
    assert not ref.find(quote)  # not a strict match
    spans = ref.find_tolerant(quote)
    assert spans and OCR_TEXT[spans[0].start:spans[0].end].strip()


@pytest.mark.parametrize("quote", [
    "A constituted system has a suitable user interface and a second device that is connected.",  # a changed word
    "Bluetooth. WiFi.",                                                                          # punctuation differs
    "A constituted system, has a suitable user interface",                                       # an added comma
])
def test_tolerant_tier_rejects_other_differences(quote):
    assert not _RT(OCR_TEXT).find_tolerant(quote)
