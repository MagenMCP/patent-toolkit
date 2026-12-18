"""Page maps of library documents stored in the database: status, recording from the kept PDF, and quote locators.
The pure record (make_record / check_record, constants) lives in toolkit.pdflocate.pagemap and is re-exported."""

from __future__ import annotations

import bisect
import json
from typing import Any, Optional

from toolkit.pdflocate.pagemap import (INVALID, KIND_LABELS, KIND_PDF, KIND_RFC, NO_MAP, VALID, PageLocation,  # noqa: F401
                                       PageMapError, PageMapStatus, _invalid_flag, check_record, make_record)
from toolkit.quoteverify.quotes import sha256_text
from toolkit.rfclib.db import Database


def _row(db: Database, document_id: Any) -> dict:
    row = db.query_one("SELECT content_text, page_map_json, metadata_json FROM documents WHERE document_id = ?",
                       (str(document_id),))
    if row is None:
        raise PageMapError(f"document not found: {document_id}")
    return row


def _import_problem(row: dict) -> Optional[str]:
    """Why the library import could not verify page numbers (metadata "page_map_problem"), if it recorded one."""
    try:
        meta = json.loads(row.get("metadata_json") or "{}")
    except ValueError:
        return None
    problem = meta.get("page_map_problem") if isinstance(meta, dict) else None
    return problem if isinstance(problem, str) and problem else None


def _problem_flag(problem: str) -> str:
    return (f"page numbers could not be verified ({problem}): needs human review; "
            "page numbers are estimates")


def page_map_status(db: Database, document_id: Any) -> PageMapStatus:
    row = _row(db, document_id)
    rec, why = check_record(row["page_map_json"], row["content_text"])
    if rec is not None:
        return PageMapStatus(VALID, None, len(rec["pages"]))
    if why:
        return PageMapStatus(INVALID, _invalid_flag(why))
    problem = _import_problem(row)
    if problem:
        return PageMapStatus(INVALID, _problem_flag(problem))
    return PageMapStatus(NO_MAP)


def record_page_map(db: Database, document_id: Any) -> PageMapStatus:
    """Build the map from the document's kept PDF; refuse unless that PDF extracts to exactly the stored text."""
    from toolkit.common.security import DocumentParserSafety, PathSecurity, SecurityError
    from toolkit.rfclib.sourcefiles import PDF_KEPT, source_file_status
    row = _row(db, document_id)
    status = source_file_status(db, document_id)
    if status.status != PDF_KEPT:
        raise PageMapError(f"no unchanged PDF is kept for this document ({status.status}); no page map recorded")
    try:
        text, pages = DocumentParserSafety.extract_pdf_text_and_pages(
            PathSecurity().resolve_safe(status.path, "docs"))
    except (SecurityError, Exception) as e:  # an unreadable PDF is a refusal, not a crash
        raise PageMapError(f"the PDF could not be read: {e}") from e
    if sha256_text(text) != sha256_text(row["content_text"] or ""):
        raise PageMapError("the stored text is not what this PDF extracts to; no page map recorded "
                           "(offsets would not line up)")
    with db.transaction():
        db.execute("UPDATE documents SET page_map_json = ? WHERE document_id = ?",
                   (json.dumps(make_record(text, pages)), str(document_id)))
    return page_map_status(db, document_id)


class PageLocator:
    """Pages of quotes, from the page maps. Reads each document's map once."""

    def __init__(self, db: Database):
        self.db = db
        self._cache: dict[str, tuple[Optional[dict], Optional[str]]] = {}
        self._sections_cache: dict[str, list] = {}

    def _map(self, document_id: Any) -> tuple[Optional[dict], Optional[str]]:
        key = str(document_id)
        if key not in self._cache:
            try:
                row = _row(self.db, document_id)
                self._cache[key] = check_record(row["page_map_json"], row["content_text"])
            except PageMapError:
                self._cache[key] = (None, None)
        return self._cache[key]

    def _sections(self, document_id: Any) -> list:
        key = str(document_id)
        if key not in self._sections_cache:
            sections: list = []
            try:
                row = _row(self.db, document_id)
                meta = json.loads(row.get("metadata_json") or "{}")
                if isinstance(meta, dict) and meta.get("doc_type") == "rfc":
                    from toolkit.rfclib.sections import detect_sections
                    sections = detect_sections(row["content_text"] or "")
            except (PageMapError, ValueError):
                sections = []
            self._sections_cache[key] = sections
        return self._sections_cache[key]

    def locate(self, document_id: Any, char_start: int, char_end: int) -> PageLocation:
        """Page (from the page map) and, for RFCs, the section (from the document's own headings)."""
        page = self._locate_page(document_id, char_start, char_end)
        sections = self._sections(document_id)
        if not sections:
            return page
        from toolkit.rfclib.sections import SECTION_SOURCE, section_label
        first = section_label(sections, char_start)
        last = section_label(sections, max(char_end - 1, char_start))
        if first is None or last is None:
            return page
        from toolkit.rfclib.locators import section_locator
        return PageLocation(page.label, page.flag, section_locator(first, last, SECTION_SOURCE))

    def _locate_page(self, document_id: Any, char_start: int, char_end: int) -> PageLocation:
        rec, why = self._map(document_id)
        if why:
            return PageLocation(None, _invalid_flag(why))
        if rec is None:
            try:
                problem = _import_problem(_row(self.db, document_id))
            except PageMapError:
                problem = None
            return PageLocation(None, _problem_flag(problem) if problem else None)
        starts = [p[1] for p in rec["pages"]]

        def page_at(pos: int) -> Optional[int]:
            i = bisect.bisect_right(starts, pos) - 1
            if i < 0:
                return None
            n, s, e = rec["pages"][i]
            return n if s <= pos < e else None

        first = page_at(char_start)
        last = page_at(max(char_end - 1, char_start))
        if first is None or last is None:
            return PageLocation(None, "the quote lies outside the page map: needs human review")
        labels = rec.get("labels")
        if labels is not None:  # printed labels exactly as in the document ("iii", "12")
            first, last = labels[first - 1], labels[last - 1]
            if first is None or last is None:
                return PageLocation(None, "the quote lies on an unnumbered page (the cover): no printed page "
                                          "number exists for it; needs human review")
        where = f"page {first}" if first == last else f"pages {first}-{last}"
        return PageLocation(f"{where} ({KIND_LABELS[rec.get('kind', KIND_PDF)]})", None)
