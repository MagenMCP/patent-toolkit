"""The shared submission PDF of a library document (`attach_library_pdf(db, <rfc-number>, <path>)`).

The contest requires a PDF of every reference. The tool never downloads one: the owner downloads it by hand for the
references he submits and places it under the documents directory. This records the file, its SHA-256, and checks
that the PDF's own text names the RFC number and the index title (fail closed: anything else is refused). The slot
is on the shared library document, so it serves every contest. No page map is built from it.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from toolkit.rfclib.db import Database
from toolkit.rfclib.rfc_import import _FORMS, _normalise_title
from toolkit.common.security import DocumentParserSafety, PathSecurity, SecurityError
from toolkit.rfclib.sourcefiles import SourceFileError, SourceFileStatus, source_file_status

_CHECK_CHARS = 20000  # the number and the title are on the first page


class LibraryPdfError(SourceFileError):
    """The PDF cannot be recorded for this library document."""


def attach_library_pdf(db: Database, rfc_number: int, relative_path: str) -> SourceFileStatus:
    identifier = f"RFC {int(rfc_number)}"
    rows = db.query("SELECT document_id, title FROM documents WHERE source_identifier = ? AND origin = 'library'",
                    (identifier,))
    if not rows:
        raise LibraryPdfError(f"{identifier} is not in the library (import the mirror first)")
    if len(rows) > 1:
        raise LibraryPdfError(f"{identifier} is in the library more than one time (kept earlier versions); "
                              "resolve that before attaching a PDF")
    document_id, title = rows[0]["document_id"], rows[0]["title"] or ""
    try:
        path = PathSecurity().resolve_safe(relative_path, "docs")
    except SecurityError as e:
        raise LibraryPdfError(f"path not allowed: {e}") from e
    if path.suffix.lower() != ".pdf":
        raise LibraryPdfError("the file must be a .pdf")
    if not path.is_file():
        raise LibraryPdfError(f"file not found under the documents directory: {relative_path}")
    try:
        with open(path, "rb") as f:
            head = f.read(8)
        if not head.startswith(b"%PDF-"):
            raise LibraryPdfError("the file is not a PDF (no %PDF- header)")
        text, _ = DocumentParserSafety.extract_pdf_text_and_pages(path)
    except LibraryPdfError:
        raise
    except Exception as e:  # an unreadable or oversized PDF is a refusal, not a crash
        raise LibraryPdfError(f"the PDF could not be read: {e}") from e
    first = text[:_CHECK_CHARS]
    if int(rfc_number) not in {int(m) for m in re.findall(_FORMS, first, re.IGNORECASE)}:
        raise LibraryPdfError(f"the PDF's text does not name {identifier}: this is not that RFC's PDF")
    wanted = _normalise_title(title)
    if not wanted or f" {wanted} " not in f" {_normalise_title(first)} ":
        raise LibraryPdfError(f"the PDF's text does not contain the title of {identifier} ({title!r})")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    stored = path.relative_to(PathSecurity().docs_dir).as_posix()
    with db.transaction():
        db.execute("UPDATE documents SET pdf_path = ?, pdf_sha256 = ? WHERE document_id = ?",
                   (stored, digest, document_id))
    return source_file_status(db, document_id)
