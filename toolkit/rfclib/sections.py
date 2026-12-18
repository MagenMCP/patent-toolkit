"""Section numbers read from an RFC's own numbered headings ("4.2.  Title", "Appendix A.  Title", "A.1.  Title").

The locator is exact in the sense that it is the document's own heading, not an estimate. It is only given when
headings are found and pass a sequence check; otherwise there is no section locator at all.

A heading is a line that starts in column 0 (optionally after a form feed; centred all-capitals headings may be
indented) with its number, then a title that
starts with a letter, and no dot leaders (table-of-contents lines). A numbered line is accepted only if it follows
the numbering: top-level numbers count up from 1, "N.M" needs "N" and counts up from 1, appendices are A, B, ...
This rejects list items ("1.  first item" inside a section), author lines ("S. Crocker") and table-of-contents
lines. If the numbering restarts at "1" right after candidates that sit on adjacent lines (a table of contents
without leaders) those candidates are dropped; a "1." later in the body (a list item) is just rejected.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from typing import Optional

SECTION_SOURCE = "from document headings"
_MIN_HEADINGS = 2
_MAX_DEPTH = 5
_TOC_MAX_GAP = 160  # characters between consecutive "headings" of a table of contents (lines, no body text)

_LINE = re.compile(
    r"^\f?(?P<indent>[ \t]*)(?P<app>Appendix\s+)?(?P<num>(?:\d{1,3}|[A-Z])(?:\.\d{1,3}){0,%d})\.?[ \t]+(?P<title>[A-Za-z(][^\n]*?)[ \t]*$"
    % (_MAX_DEPTH - 1), re.MULTILINE)
_LEADERS = re.compile(r"(?:\.\s?){3,}|\.{3,}")


@dataclass(frozen=True)
class Section:
    label: str  # "4.2", "Appendix A", "A.1"
    start: int  # offset of the heading line in the stored text


def detect_sections(text: str) -> list[Section]:
    found: list[Section] = []
    accepted: set[tuple] = set()  # keys accepted so far: ints for numbers, ("A",...) for appendices
    children: dict[tuple, int] = {}  # parent key -> last child number
    last_top = 0
    last_letter: Optional[str] = None

    def reset() -> None:
        nonlocal last_top, last_letter
        found.clear(); accepted.clear(); children.clear()
        last_top, last_letter = 0, None

    for m in _LINE.finditer(text):
        if _LEADERS.search(m["title"]):
            continue
        letters = [c for c in m["title"] if c.isalpha()]
        if m["indent"] and not (letters and all(c.isupper() for c in letters)):
            continue  # an indented heading is accepted only as a centred all-capitals one ("   1.  INTRODUCTION")
        parts = m["num"].split(".")
        start = m.start() + (1 if text.startswith("\f", m.start()) else 0)  # the heading line, after any form feed
        if parts[0].isdigit():
            key = tuple(int(p) for p in parts)
            if m["app"]:
                continue
            if key == (1,) and (1,) in accepted:
                starts = [s.start for s in found]
                if len(starts) >= 2 and max(b - a for a, b in zip(starts, starts[1:])) <= _TOC_MAX_GAP:
                    reset()  # numbering restarted and the earlier "headings" sat on adjacent lines: a contents list
            if len(key) == 1:
                if key[0] != last_top + 1:
                    continue
                last_top = key[0]
            else:
                parent = key[:-1]
                if parent not in accepted or key[-1] != children.get(parent, 0) + 1:
                    continue
            accepted.add(key)
            children[key[:-1]] = key[-1]
            label = m["num"]
        else:
            letter = parts[0]
            if len(parts) == 1:
                expected = "A" if last_letter is None else chr(ord(last_letter) + 1)
                # a bare "A.  Title" needs the word Appendix, or an earlier numbered section
                if letter != expected or (not m["app"] and not accepted):
                    continue
                last_letter = letter
                key = (letter,)
                label = f"Appendix {letter}" if m["app"] else letter
            else:
                key = (letter,) + tuple(int(p) for p in parts[1:])
                parent = key[:-1]
                if parent not in accepted or key[-1] != children.get(parent, 0) + 1:
                    continue
                label = m["num"]
            accepted.add(key)
            children[key[:-1]] = key[-1] if len(key) > 1 else 0
        found.append(Section(label, start))
    return found if len(found) >= _MIN_HEADINGS else []


def section_label(sections: list[Section], offset: int) -> Optional[str]:
    """The label of the section containing the offset, or None before the first heading (or without sections)."""
    if not sections:
        return None
    i = bisect.bisect_right([s.start for s in sections], offset) - 1
    return sections[i].label if i >= 0 else None
