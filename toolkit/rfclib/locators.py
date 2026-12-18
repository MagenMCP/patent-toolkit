"""Section locator label for library documents (exact, read from the document's own numbered headings)."""

from __future__ import annotations


def section_locator(first: str, last: str, source: str) -> str:
    """'Section 4.2 (from document headings)' or 'Sections 4.2-4.3 (...)': exact, read from the document's own
    numbered headings (library RFCs), not an estimate."""
    where = f"Section {first}" if first == last else f"Sections {first}-{last}"
    return f"{where} ({source})"
