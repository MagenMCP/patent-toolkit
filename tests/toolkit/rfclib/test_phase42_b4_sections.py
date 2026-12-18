"""Section locators for RFCs: derived from the document's own numbered headings, exact, never estimated."""

from __future__ import annotations

import pytest

from toolkit.rfclib.sections import SECTION_SOURCE, detect_sections, section_label

MODERN = """\
Network Working Group                                           T. Writer
Request for Comments: 9999                                  Example Corp
Category: Standards Track                                     March 2003


                        Synthetic Protocol

Table of Contents

   1.  Introduction  . . . . . . . . . . . . . . . . . . . . . . .  2
   2.  Operation . . . . . . . . . . . . . . . . . . . . . . . . .  3
     2.1.  Hello . . . . . . . . . . . . . . . . . . . . . . . . .  3
   Appendix A.  Examples . . . . . . . . . . . . . . . . . . . . .  9

1.  Introduction

   The first section text, with a list:

   1.  first item
   2.  second item

2.  Operation

   Operation text.

2.1.  Hello

   The client says hello.

2.2.  Answer

   The server answers.

3.  Security Considerations

   None.

Appendix A.  Examples

   Example text.

A.1.  First Example

   Deep example text.
"""


def where(text, needle):
    return text.index(needle)


class TestDetect:
    def test_numbered_headings_in_order(self):
        labels = [s.label for s in detect_sections(MODERN)]
        assert labels == ["1", "2", "2.1", "2.2", "3", "Appendix A", "A.1"]

    def test_toc_and_list_items_are_not_headings(self):
        secs = {s.label: s.start for s in detect_sections(MODERN)}
        assert secs["1"] == MODERN.index("1.  Introduction\n\n   The first")
        assert secs["2"] == MODERN.index("2.  Operation\n\n   Operation text")

    def test_label_at_an_offset(self):
        secs = detect_sections(MODERN)
        assert section_label(secs, where(MODERN, "The client says hello")) == "2.1"
        assert section_label(secs, where(MODERN, "The server answers")) == "2.2"
        assert section_label(secs, where(MODERN, "Deep example text")) == "A.1"
        assert section_label(secs, where(MODERN, "The first section text")) == "1"

    def test_before_the_first_heading_there_is_no_section(self):
        assert section_label(detect_sections(MODERN), where(MODERN, "Synthetic Protocol")) is None

    def test_old_style_toc_with_dot_leaders_and_author_lines_are_not_headings(self):
        text = ("Network Working Group                                  S. Crocker\n\n"
                "S. Crocker\nUCLA\n\n1. Introduction .......... 2\n2. Details .......... 3\n\n"
                "1. Introduction\n\n   text\n\n2. Details\n\n   more text\n")
        assert [s.label for s in detect_sections(text)] == ["1", "2"]

    def test_toc_without_leaders_is_replaced_by_the_real_headings(self):
        text = "1.  Introduction\n2.  Details\n\n1.  Introduction\n\n   body one\n\n2.  Details\n\n   body two\n"
        secs = detect_sections(text)
        assert [s.label for s in secs] == ["1", "2"]
        assert secs[0].start == text.index("1.  Introduction\n\n   body one")

    def test_a_later_list_item_numbered_1_does_not_discard_the_real_headings(self):
        body = "   " + "word " * 80 + "\n\n"
        text = f"1.  One\n\n{body}2.  Two\n\n{body}3.  Three\n\n{body}  1.  CLOSED     LISTEN\n\n{body}"
        assert [s.label for s in detect_sections(text)] == ["1", "2", "3"]

    def test_headings_after_a_form_feed_are_found(self):
        text = "1.  Introduction\n\n   a\n\f2.  Next\n\n   b\n"
        assert [s.label for s in detect_sections(text)] == ["1", "2"]

    def test_text_without_numbered_headings_has_no_sections(self):
        assert detect_sections("A letter\n\nJust prose.\n\nMore prose.\n") == []

    def test_a_single_stray_heading_is_not_enough(self):
        assert detect_sections("1.  Only one\n\n   text\n") == []

    def test_centred_all_caps_headings_are_found_but_mixed_case_indented_lines_are_not(self):
        text = ("                            1.  INTRODUCTION\n\n   text\n\n2.  THE PHILOSOPHY\n\n   more\n\n"
                "2.1.  Elements of the System\n\n   x\n\n   3.  Not a heading here\n")
        assert [s.label for s in detect_sections(text)] == ["1", "2", "2.1"]

    def test_headings_must_start_the_line(self):
        assert detect_sections("   1.  Indented\n   2.  Also indented\n") == []

    def test_skipped_numbers_do_not_start_a_section(self):
        text = "1.  One\n\n   x\n\n5.  Five\n\n   y\n\n2.  Two\n\n   z\n"
        assert [s.label for s in detect_sections(text)] == ["1", "2"]


