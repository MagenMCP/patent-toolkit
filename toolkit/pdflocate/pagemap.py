"""Page numbers from the PDF itself.

When a document's text is extracted from a PDF page by page, the page map records which characters of the stored
text came from which page: page number -> [char_start, char_end). A quote's page is then read from its offsets,
and shown as "page N (from PDF page map)" (or "pages N-M" across a break). Without a map the locator stays
"estimated, not verified" (evidence/citations.py).

The map is fingerprinted together with the text it was built from. If the stored text no longer hashes to what the
map was built from, or the map itself was altered, it is invalid: no page is shown, the locator falls back to the
estimate and the reference is flagged "needs human review". A map is only ever recorded when the kept PDF (its
SHA-256 unchanged) extracts to exactly the stored text.
"""

from __future__ import annotations

import bisect
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Optional

from toolkit.quoteverify.quotes import sha256_text

MAP_VERSION = 1
SOURCE_LABEL = "from PDF page map"
KIND_PDF = "pdf"
KIND_RFC = "rfc_printed"  # pages of an RFC text, numbered by its printed "[Page N]" footers
KIND_LABELS = {KIND_PDF: SOURCE_LABEL, KIND_RFC: "RFC printed page"}

NO_MAP = "no_page_map"
VALID = "page_map"
INVALID = "page_map_invalid"


class PageMapError(ValueError):
    """A page map cannot be recorded."""


@dataclass(frozen=True)
class PageMapStatus:
    status: str
    flag: Optional[str] = None
    pages: int = 0


@dataclass(frozen=True)
class PageLocation:
    label: Optional[str]  # "page 2 (from PDF page map)", or None -> use the estimate
    flag: Optional[str] = None
    section: Optional[str] = None  # "Section 4.2 (from document headings)": exact, RFCs only

    @property
    def where(self) -> Optional[str]:
        """Section and verified page together, e.g. "Section 2 (from document headings), page 2 (RFC printed page)"."""
        return ", ".join(x for x in (self.section, self.label) if x) or None


def _fingerprint(text_sha256: str, pages: list, kind: str = KIND_PDF, labels: Optional[list] = None) -> str:
    parts = [MAP_VERSION, text_sha256, pages] + ([kind] if kind != KIND_PDF else [])  # PDF maps keep their form
    if labels is not None:
        parts.append(labels)  # printed page labels ("iii", "12"; None for an unnumbered page) are part of the map
    canon = json.dumps(parts, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def make_record(text: str, pages: list[tuple[int, int, int]], kind: str = KIND_PDF,
                labels: Optional[list[Optional[str]]] = None) -> dict[str, Any]:
    if kind not in KIND_LABELS:
        raise PageMapError(f"unknown page map kind: {kind}")
    plist = [[int(n), int(s), int(e)] for n, s, e in pages]
    digest = sha256_text(text)
    if labels is not None and len(labels) != len(plist):
        raise PageMapError("page labels and page ranges differ in number")
    rec = {"version": MAP_VERSION, "text_sha256": digest, "pages": plist,
           "fingerprint": _fingerprint(digest, plist, kind, labels)}
    if kind != KIND_PDF:
        rec["kind"] = kind
    if labels is not None:
        rec["labels"] = list(labels)
    return rec


def check_record(raw: Optional[str], text: Optional[str]) -> tuple[Optional[dict], Optional[str]]:
    """(record, None) when valid for this text; (None, reason) when not; (None, None) when there is no map."""
    if raw is None:
        return None, None
    try:
        rec = json.loads(raw)
        pages = rec["pages"]
        if (rec["version"] != MAP_VERSION or not isinstance(pages, list) or not pages
                or not all(isinstance(p, list) and len(p) == 3 and all(isinstance(x, int) for x in p) for p in pages)):
            raise ValueError("malformed")
        kind = rec.get("kind", KIND_PDF)
        if kind not in KIND_LABELS:
            raise ValueError("unknown kind")
        labels = rec.get("labels")
        if labels is not None and (not isinstance(labels, list) or len(labels) != len(pages)
                                   or not all(x is None or isinstance(x, str) for x in labels)):
            raise ValueError("malformed labels")
        if rec["fingerprint"] != _fingerprint(rec["text_sha256"], pages, kind, labels):
            return None, "the page map itself was altered"
    except (ValueError, KeyError, TypeError):
        return None, "the page map is unreadable"
    if text is None or rec["text_sha256"] != sha256_text(text):
        return None, "the document text changed after the page map was built"
    prev = 0
    for number, start, end in pages:
        if start != prev or end < start or number < 1:
            return None, "the page map's ranges are not contiguous"
        prev = end
    if prev > len(text):
        return None, "the page map is longer than the text"
    return rec, None


def _invalid_flag(reason: str) -> str:
    return (f"page map no longer valid ({reason}): needs human review; page numbers fall back to estimates "
            "until the map is rebuilt")
