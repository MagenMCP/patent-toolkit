"""Inert rendering of untrusted text in Markdown outputs.

Anything that came from a document, a source, an import, or a stored note (titles, authors,
publisher, URL, quotes, notes) is DATA. It must never become Markdown structure or look like
a line our own code generated ("- verified quote ..."). Two renderers:

- `md_inline(text)`: one line, whitespace collapsed, Markdown control characters backslash-escaped.
- `md_fence(text)`: a fenced code block holding the text byte for byte; used for quotations.
- `md_code(text)`: one line in a code span (whitespace collapsed); for short single-line values only.

JSON outputs keep exact text; only the Markdown rendering is changed.
"""

from __future__ import annotations

import re

_WHITESPACE = re.compile(r"[\s\x00-\x1f\x7f-\x9f\u2028\u2029]+")
_CONTROL = re.compile(r"([\\`*_\[\]<>|#~!&])")
# A line may start a block (bullet, ordered list, thematic break "---", setext underline "===",
# table delimiter ":---:", definition ":"): escape any leading -, +, =, : (not only before a space),
# and the dot or paren of a leading list number.
_LEADING = re.compile(r"^(?:([-+=:])|(\d+)([.)])(?=\s|$))")


def collapse(text: object) -> str:
    """Newlines, tabs and other control/separator characters become single spaces."""
    return _WHITESPACE.sub(" ", "" if text is None else str(text)).strip()


def md_inline(text: object) -> str:
    """Untrusted text as inert inline Markdown on one line."""
    one = _CONTROL.sub(r"\\\1", collapse(text))
    return _LEADING.sub(lambda m: f"\\{m[1]}" if m[1] else f"{m[2]}\\{m[3]}", one)


def md_code(text: object) -> str:
    """Untrusted text in a code span, newlines collapsed; the fence is longer than any backtick run inside."""
    one = collapse(text)
    longest = max((len(m) for m in re.findall(r"`+", one)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if one.startswith("`") or one.endswith("`") else ""
    return f"{fence}{pad}{one}{pad}{fence}"


def md_fence(text: object) -> list[str]:
    """Lines of a fenced code block that holds `text` EXACTLY (newlines, spaces, tabs, backticks).

    The fence is longer than any backtick run in the text, so nothing inside can close it or act as
    Markdown. Used for quotations, which must reach the reader byte for byte.
    """
    body = "" if text is None else str(text)
    longest = max((len(m) for m in re.findall(r"`+", body)), default=0)
    fence = "`" * max(3, longest + 1)
    return [fence, *body.split("\n"), fence]
