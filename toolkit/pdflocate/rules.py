"""Thresholds of the patent PDF reader. Starting values (unvalidated against real scans); pass your own to
`import_pdf(path, rules)`."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LocateRules:
    # Line-number map: at least this many margin numbers (5, 10, ...) are needed on a page to trust its lines.
    min_margin_numbers: int = 4
    # A paragraph map is trusted only if at least this share of the numbers 1..max were found in order.
    min_paragraph_coverage: float = 0.8
    # Text this close to the top edge of a page (points) is the running header or the column numbers, not body text.
    page_header_band_pt: float = 72.0

    def __post_init__(self) -> None:
        if self.min_margin_numbers < 2:
            raise ValueError("min_margin_numbers must be at least 2")
        if not 0.0 <= self.min_paragraph_coverage <= 1.0:
            raise ValueError("min_paragraph_coverage must be between 0 and 1")
        if self.page_header_band_pt <= 0:
            raise ValueError("page_header_band_pt must be positive")
