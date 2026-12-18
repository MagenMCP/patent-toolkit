"""The original file (PDF, or another source file) kept for each reference, with its SHA-256.

The contest requires a PDF of each prior-art reference (a link only if no PDF exists). The tool never
downloads one: the owner places the file under the documents directory and records it here. The SHA-256
is of the file's bytes (not of the extracted text, which `content_hash` covers), and it is re-computed
whenever the status is read, so a file that was replaced or removed is flagged.

Fail closed: anything other than a verified, unchanged PDF is reported as "needs human review".
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from toolkit.common.config import get_config
from toolkit.rfclib.db import Database
from toolkit.common.security import PathSecurity, SecurityError

PDF_KEPT = "pdf_kept"
FILE_KEPT_NOT_PDF = "source_file_kept_not_pdf"
NO_PDF_OBTAINABLE = "no_pdf_obtainable"
NO_PDF_KEPT = "no_pdf_kept"
FILE_MISSING = "kept_file_missing"
FILE_CHANGED = "kept_file_changed"

ALLOWED_SUFFIXES = {"pdf": "application/pdf", "html": "text/html", "htm": "text/html",
                    "txt": "text/plain", "xml": "application/xml", "md": "text/markdown"}
_CHUNK = 1024 * 1024


class SourceFileError(ValueError):
    """The file or the request cannot be recorded."""


@dataclass(frozen=True)
class SourceFileStatus:
    status: str
    sha256: Optional[str] = None
    path: Optional[str] = None
    link: Optional[str] = None
    flag: Optional[str] = None  # None only for an unchanged, verified PDF
    needs_human_review: bool = True


def _max_bytes() -> int:
    return get_config().storage.max_pdf_size_mb * 1024 * 1024


def _hash_file(path: Path) -> tuple[str, int, bytes]:
    """SHA-256, size and the first bytes of the file, read in chunks."""
    digest, size, head = hashlib.sha256(), 0, b""
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK):
            if not head:
                head = chunk[:8]
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size, head


def _document_row(db: Database, document_id: Any) -> dict:
    row = db.query_one("SELECT document_id, source_identifier, file_path, source_file_sha256, pdf_path, pdf_sha256, metadata_json, origin "
                       "FROM documents "
                       "WHERE document_id = ?", (str(document_id),))
    if row is None:
        raise SourceFileError(f"document not found: {document_id}")
    return row


def _refuse_library(row: dict) -> None:
    """A library document is shared by every contest: one contest must not change its kept file or flags."""
    if row.get("origin") == "library":
        raise SourceFileError("this is a shared library document (its file comes from the library import); "
                              "it cannot be changed from one contest. Record its submission PDF once, for every "
                              "contest, with: attach_library_pdf(db, <rfc-number>, <path>)")


def _metadata(row: dict) -> dict:
    try:
        meta = json.loads(row["metadata_json"] or "{}")
    except ValueError:
        raise SourceFileError("the document's metadata is unreadable; fix it before recording a file")
    if not isinstance(meta, dict):
        raise SourceFileError("the document's metadata is not an object; fix it before recording a file")
    return meta


def attach_source_file(db: Database, document_id: Any, relative_path: str) -> SourceFileStatus:
    """Record a file under the documents directory as the original of a document, with its SHA-256."""
    row = _document_row(db, document_id)
    _refuse_library(row)
    meta = _metadata(row)
    paths = PathSecurity()
    try:
        path = paths.resolve_safe(relative_path, "docs")
    except SecurityError as e:
        raise SourceFileError(f"path not allowed: {e}") from e
    if not path.is_file():
        raise SourceFileError(f"file not found under the documents directory: {relative_path}")
    suffix = path.suffix.lower().lstrip(".")
    if suffix not in ALLOWED_SUFFIXES:
        raise SourceFileError(f"unsupported file type '.{suffix}' (allowed: {', '.join(sorted(ALLOWED_SUFFIXES))})")
    if path.stat().st_size > _max_bytes():
        raise SourceFileError(f"file too large ({path.stat().st_size} bytes)")
    digest, size, head = _hash_file(path)
    if size == 0:
        raise SourceFileError("file is empty")
    if suffix == "pdf" and not head.startswith(b"%PDF-"):
        raise SourceFileError("file has a .pdf name but is not a PDF (no %PDF- header)")
    meta.pop("no_pdf_obtainable", None)
    stored_path = path.relative_to(paths.docs_dir).as_posix()
    with db.transaction():
        db.execute("UPDATE documents SET file_path = ?, file_size_bytes = ?, mime_type = ?, "
                   "source_file_sha256 = ?, page_map_json = NULL, metadata_json = ? WHERE document_id = ?",
                   (stored_path, size, ALLOWED_SUFFIXES[suffix], digest, json.dumps(meta), str(document_id)))
    return source_file_status(db, document_id)


def mark_no_pdf(db: Database, document_id: Any, reason: str, link: str) -> SourceFileStatus:
    """Record, by hand, that no PDF of this reference can be obtained, with the link to submit instead."""
    row = _document_row(db, document_id)
    _refuse_library(row)
    meta = _metadata(row)
    if not (reason or "").strip():
        raise SourceFileError("a reason is required")
    parsed = urlparse((link or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SourceFileError("a http(s) link is required (the contest accepts a link only when no PDF exists)")
    meta["no_pdf_obtainable"] = {"reason": reason.strip(), "link": link.strip(),
                                 "recorded_at": datetime.now(timezone.utc).isoformat()}
    with db.transaction():
        db.execute("UPDATE documents SET metadata_json = ? WHERE document_id = ?",
                   (json.dumps(meta), str(document_id)))
    return source_file_status(db, document_id)


def _library_pdf_status(stored_path: str, stored_hash: str) -> SourceFileStatus:
    try:
        path = PathSecurity().resolve_safe(stored_path, "docs")
    except SecurityError:
        return SourceFileStatus(FILE_MISSING, sha256=stored_hash, path=stored_path,
                                flag="the recorded PDF path is not allowed: needs human review")
    if not path.is_file():
        return SourceFileStatus(FILE_MISSING, sha256=stored_hash, path=stored_path,
                                flag="the attached PDF is missing: needs human review; restore it")
    current, _, _ = _hash_file(path)
    if current != stored_hash:
        return SourceFileStatus(FILE_CHANGED, sha256=stored_hash, path=stored_path,
                                flag=f"the attached PDF changed since it was recorded (now {current}): "
                                     "needs human review")
    return SourceFileStatus(PDF_KEPT, sha256=stored_hash, path=stored_path, needs_human_review=False)


def _library_status(db: Database, row: dict, library_root: Optional[Path]) -> SourceFileStatus:
    """A library document's submission PDF if one was attached; else the file the import read from the mirror."""
    if row.get("pdf_sha256"):
        return _library_pdf_status(row["pdf_path"], row["pdf_sha256"])
    stored_path, stored_hash = row["file_path"], row["source_file_sha256"]
    if not (stored_path and stored_hash):
        return SourceFileStatus(NO_PDF_KEPT, flag="source file record is incomplete (path or SHA-256 "
                                "missing): needs human review; no PDF can be shown to be kept")
    if library_root is None:
        recorded = db.query_one("SELECT root_path FROM libraries WHERE name = 'rfc'")  # where the import read it
        library_root = recorded["root_path"] if recorded and recorded["root_path"] else None
    if library_root is None:
        try:
            from toolkit.rfclib.rfc_import import resolve_mirror_path
            library_root = resolve_mirror_path(None)
        except Exception:
            return SourceFileStatus(FILE_MISSING, sha256=stored_hash, path=stored_path,
                                    flag="the library mirror directory is not configured: needs human review")
    try:
        root = Path(library_root).expanduser().resolve()
        path = (root / stored_path).resolve()
    except OSError:
        return SourceFileStatus(FILE_MISSING, sha256=stored_hash, path=stored_path,
                                flag="the library mirror directory cannot be read: needs human review")
    if Path(stored_path).is_absolute() or not path.is_relative_to(root):
        return SourceFileStatus(FILE_MISSING, sha256=stored_hash, path=stored_path,
                                flag="the recorded file path is not allowed: needs human review")
    if not path.is_file():
        return SourceFileStatus(FILE_MISSING, sha256=stored_hash, path=stored_path,
                                flag="the kept file is missing from the library mirror: needs human review")
    current, _, _ = _hash_file(path)
    if current != stored_hash:
        return SourceFileStatus(FILE_CHANGED, sha256=stored_hash, path=stored_path,
                                flag=f"the kept file changed since it was imported (now {current}): needs human review")
    if path.suffix.lower() == ".pdf":
        return SourceFileStatus(PDF_KEPT, sha256=stored_hash, path=stored_path, needs_human_review=False)
    m = re.fullmatch(r"RFC (\d+)", row.get("source_identifier") or "")
    if path.suffix.lower() != ".pdf" and m:
        # an action item for the owner, who downloads the PDF by hand; the tool never downloads it
        return SourceFileStatus(FILE_KEPT_NOT_PDF, sha256=stored_hash, path=stored_path,
                                flag=f"Before submitting: download the PDF from "
                                     f"https://www.rfc-editor.org/rfc/rfc{m[1]}.pdf and attach it "
                                     "(contest rules require a PDF).")
    return SourceFileStatus(FILE_KEPT_NOT_PDF, sha256=stored_hash, path=stored_path,
                            flag="source file kept but it is not a PDF: the contest requires a PDF "
                                 "unless none exists")


def source_file_status(db: Database, document_id: Any, library_root: Optional[Path] = None) -> SourceFileStatus:
    """What is kept for the document, checked against the file as it is now."""
    row = _document_row(db, document_id)
    if row.get("origin") == "library":
        return _library_status(db, row, library_root)
    stored_path, stored_hash = row["file_path"], row["source_file_sha256"]
    if stored_path or stored_hash:
        if not (stored_path and stored_hash):
            return SourceFileStatus(NO_PDF_KEPT, flag="source file record is incomplete (path or SHA-256 "
                                    "missing): needs human review; no PDF can be shown to be kept")
        try:
            path = PathSecurity().resolve_safe(stored_path, "docs")
        except SecurityError:
            return SourceFileStatus(FILE_MISSING, sha256=stored_hash, path=stored_path,
                                    flag="the recorded file path is not allowed: needs human review")
        if not path.is_file():
            return SourceFileStatus(FILE_MISSING, sha256=stored_hash, path=stored_path,
                                    flag="the kept file is missing: needs human review; restore it")
        current, _, _ = _hash_file(path)
        if current != stored_hash:
            return SourceFileStatus(FILE_CHANGED, sha256=stored_hash, path=stored_path,
                                    flag=f"the kept file changed since it was recorded (now {current}): "
                                         "needs human review")
        if path.suffix.lower() == ".pdf":
            return SourceFileStatus(PDF_KEPT, sha256=stored_hash, path=stored_path, needs_human_review=False)
        return SourceFileStatus(FILE_KEPT_NOT_PDF, sha256=stored_hash, path=stored_path,
                                flag="source file kept but it is not a PDF: the contest requires a PDF "
                                     "unless none exists")
    try:
        marker = _metadata(row).get("no_pdf_obtainable")
    except SourceFileError:
        marker = None
    if isinstance(marker, dict) and isinstance(marker.get("link"), str) and marker["link"]:
        return SourceFileStatus(NO_PDF_OBTAINABLE, link=marker["link"],
                                flag=f"no PDF obtainable ({marker.get('reason', 'reason not recorded')}): "
                                     "submit the link instead; confirm by hand that no PDF exists")
    return SourceFileStatus(NO_PDF_KEPT, flag="no PDF kept for this reference: obtain the PDF and record it, "
                                              "or record by hand that none can be obtained (with a link)")
