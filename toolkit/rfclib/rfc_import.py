"""Import the RFC series from a local mirror directory into the shared document library.

The owner downloads the mirror by hand (rsync, text-only module, plus the official rfc-index.xml). This module
only reads that directory; it never uses the network. Every file ends in exactly one outcome, and anything
missing, unparseable, empty, oversized, garbled or inconsistent is skipped, logged and listed in the report
(fail closed): one bad file never aborts the run, an unreadable index aborts it before any write.

Dates: the index gives month and year. The publication date is recorded as `publication_record`
public-availability evidence with that precision, source "RFC Editor index" (an engineering judgment, see
docs/design/PHASE_4_2_LOCAL_LIBRARY.md). A month is never completed to a day.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import structlog
from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

from toolkit.common.config import LibraryConfig, get_config
from toolkit.rfclib.db import Database
from toolkit.quoteverify.quotes import sha256_text
from toolkit.rfclib.index import LibraryIndexer
from toolkit.rfclib.pages import KIND_RFC, make_record
from toolkit.rfclib.dates import parse_partial_date

logger = structlog.get_logger(__name__)

INDEX_NAME = "rfc-index.xml"
INDEX_SOURCE = "RFC Editor index"
SOURCE_KEY, SOURCE_NAME, SOURCE_TYPE, SOURCE_CREDIBILITY = "ietf_rfc", "IETF RFC Editor", "rfc", 0.95
ENV_MIRROR = "PATROLL_RFC_MIRROR"

_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], 1)}
_DOC_ID = re.compile(r"^RFC0*(\d{1,5})$")
_FILE = re.compile(r"^rfc0*(\d{1,5})\.txt$")
_HEADER_WINDOW = 3000
_TITLE_WINDOW = 5000
_MIN_TITLE_WORDS = 2  # a one-word title is too weak to identify a document
# "RFC 7", "RFC: 7", "RFC-7", "RFC-007", "RFC #7", "Request for Comments: 7", "Request for Comment: 7"
_FORMS = r"(?:RFC\s*[:\-#]?\s*|Request\s+for\s+Comments?\s*:?\s*)0*(\d{1,5})(?!\d)"
TITLE_MATCH_FLAG = "header did not state its RFC number; matched by filename and index title"


class LibraryImportError(RuntimeError):
    """The import cannot start or continue (no usable mirror or index)."""


@dataclass
class RfcEntry:
    number: int
    title: str
    authors: list[str]
    year: Optional[int]
    month: Optional[int]
    status: Optional[str]
    obsoletes: list[str] = field(default_factory=list)
    obsoleted_by: list[str] = field(default_factory=list)
    updates: list[str] = field(default_factory=list)
    updated_by: list[str] = field(default_factory=list)

    @property
    def date_text(self) -> Optional[str]:
        if self.year is None:
            return None
        return f"{self.year:04d}-{self.month:02d}" if self.month else f"{self.year:04d}"


@dataclass
class ImportReport:
    mirror: str
    index_sha256: str
    started_at: str
    finished_at: str = ""
    entries: list[dict] = field(default_factory=list)
    bad_index_entries: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    report_path: str = ""

    def to_json(self) -> dict:
        return {"mirror": self.mirror, "index_sha256": self.index_sha256, "started_at": self.started_at,
                "finished_at": self.finished_at, "counts": self.counts,
                "bad_index_entries": self.bad_index_entries, "entries": self.entries}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name: str):
    return next((c for c in el if _local(c.tag) == name), None)


def _text(el, name: str) -> Optional[str]:
    c = _child(el, name)
    return (c.text or "").strip() or None if c is not None else None


def _rfc_list(el, name: str) -> list[str]:
    c = _child(el, name)
    out = []
    for d in (c if c is not None else []):
        m = _DOC_ID.match((d.text or "").strip()) if _local(d.tag) == "doc-id" else None
        if m:
            out.append(f"RFC {int(m[1])}")
    return out


def parse_rfc_index(raw: bytes) -> tuple[dict[int, RfcEntry], list[int], list[str]]:
    """(entries by number, numbers listed as not issued, descriptions of unusable entries).

    Raises LibraryImportError when the index as a whole cannot be used (not XML, a DTD/entity, not an
    rfc-index, no RFC entries).
    """
    if not raw.strip():
        raise LibraryImportError("rfc-index.xml is empty")
    try:
        root = SafeET.fromstring(raw, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (SafeET.ParseError, DefusedXmlException, ValueError) as e:
        raise LibraryImportError(f"rfc-index.xml cannot be read safely: {e}") from e
    if _local(root.tag) != "rfc-index":
        raise LibraryImportError(f"rfc-index.xml has an unexpected root element {_local(root.tag)!r}")
    entries: dict[int, RfcEntry] = {}
    not_issued: list[int] = []
    bad: list[str] = []
    for el in root:
        kind = _local(el.tag)
        if kind == "rfc-not-issued-entry":
            m = _DOC_ID.match(_text(el, "doc-id") or "")
            if m:
                not_issued.append(int(m[1]))
            else:
                bad.append(f"not-issued entry without a valid RFC doc-id: {_text(el, 'doc-id')!r}")
            continue
        if kind != "rfc-entry":
            continue  # bcp-entry, fyi-entry, std-entry: not documents
        raw_id = _text(el, "doc-id")
        m = _DOC_ID.match(raw_id or "")
        title = _text(el, "title")
        if not m or not title:
            bad.append(f"entry without a valid RFC doc-id or title: doc-id {raw_id!r}, title {title!r}")
            continue
        number = int(m[1])
        if number in entries:
            bad.append(f"duplicate index entry for RFC {number} ignored")
            continue
        date_el = _child(el, "date")
        year = month = None
        if date_el is not None:
            y = _text(date_el, "year")
            year = int(y) if y and re.fullmatch(r"\d{4}", y) else None
            mo = _MONTHS.get((_text(date_el, "month") or "").lower())
            month = mo if year is not None else None  # an unknown month name leaves year precision only
        authors = [n for a in el if _local(a.tag) == "author" for n in [_text(a, "name")] if n]
        entries[number] = RfcEntry(
            number=number, title=title, authors=authors, year=year, month=month,
            status=_text(el, "current-status"), obsoletes=_rfc_list(el, "obsoletes"),
            obsoleted_by=_rfc_list(el, "obsoleted-by"), updates=_rfc_list(el, "updates"),
            updated_by=_rfc_list(el, "updated-by"))
    if not entries and not not_issued:
        raise LibraryImportError("rfc-index.xml lists no RFC entries")
    return entries, not_issued, bad


_ROMAN = re.compile(r"^(?=[ivxlcdm])m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$", re.IGNORECASE)
_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
_ARABIC = re.compile(r"^[1-9]\d*$")
_FOOTER = re.compile(r"\[Page\s+([0-9A-Za-z]+)\]\s*$")


def _roman_value(label: str) -> Optional[int]:
    if not _ROMAN.match(label):
        return None
    vals = [_ROMAN_VALUES[c] for c in label.lower()]
    return sum(-v if i + 1 < len(vals) and v < vals[i + 1] else v for i, v in enumerate(vals))


def build_rfc_pages(text: str) -> tuple[Optional[list[tuple[int, int, int]]], Optional[list[Optional[str]]],
                                         Optional[str]]:
    """Pages from form feeds, each verified against its printed "[Page N]" footer.

    Accepted layout: unnumbered leading pages (one cover with text, any number of whitespace-only pages), then roman-numeral pages i, ii, iii ...
    in strict sequence, then arabic pages 1, 2, 3 ... in strict sequence (at least one). Returns
    (pages, labels, None), labels being the printed labels exactly as written (None for the cover), or
    (None, None, reason) for anything else: page numbers then stay estimates and the document is flagged.
    """
    if "\f" not in text:
        return None, None, "no form-feed page breaks in the text, so the printed pages cannot be checked"
    parts = text.split("\f")
    trailing_extra = False
    if not parts[-1].strip():  # a trailing form feed does not start a page
        parts = parts[:-1]
        trailing_extra = True
    labels: list[Optional[str]] = []
    phase, expected = "front", 1  # front: cover / roman pages; then arabic
    covers = 0
    for index, part in enumerate(parts, 1):
        lines = [ln for ln in part.splitlines() if ln.strip()]
        m = _FOOTER.search(lines[-1]) if lines else None
        if not m:
            # Unnumbered front pages: one cover with text before any numbered page, and whitespace-only pages
            # anywhere before the first arabic page (RFC 793: blank after the cover and before page 1).
            blank = not lines
            if phase == "front" and len(parts) > 1 and (blank or (covers == 0 and expected == 1)):
                covers += not blank
                labels.append(None)
                continue
            return None, None, f"page {index} (by form feed) has no printed [Page N] footer"
        label = m[1]
        if _ARABIC.match(label):
            if phase == "front":
                phase, expected = "arabic", 1
            if int(label) != expected:
                return None, None, (f"printed footer [Page {label}] is out of sequence on form-feed page {index} "
                                    f"(expected {expected}): the [Page N] footers and the form-feed count disagree")
            expected += 1
        else:
            value = _roman_value(label)
            if phase != "front" or value is None or value != expected:
                return None, None, (f"printed footer [Page {label}] is out of sequence on form-feed page {index}: "
                                    "roman pages must run i, ii, iii ... before the arabic pages")
            expected += 1
        labels.append(label)
    if phase != "arabic":
        return None, None, "no arabic-numbered pages: only front matter was found"
    pages: list[tuple[int, int, int]] = []
    start = 0
    for index, part in enumerate(parts, 1):
        end = start + len(part) + (1 if index < len(parts) or trailing_extra else 0)
        pages.append((index, start, end))
        start = end
    pages[-1] = (pages[-1][0], pages[-1][1], len(text))
    return pages, labels, None


def build_rfc_page_map(text: str) -> tuple[Optional[list[tuple[int, int, int]]], Optional[str]]:
    """(pages, None) or (None, reason); see build_rfc_pages for the labels."""
    pages, _, problem = build_rfc_pages(text)
    return pages, problem


def resolve_mirror_path(cli_value: Optional[str] = None) -> Path:
    """The mirror argument, else PATROLL_RFC_MIRROR, else library.rfc_mirror_path. No default path."""
    value = cli_value or os.environ.get(ENV_MIRROR) or get_config().library.rfc_mirror_path
    if not value:
        raise LibraryImportError("no RFC mirror directory: pass the mirror directory, set PATROLL_RFC_MIRROR or "
                                 "library.rfc_mirror_path")
    return Path(value).expanduser()


# LEGACY NAMESPACE, DO NOT CHANGE. The id of the RFC source row is uuid5(NAMESPACE_URL, "<this>" + SOURCE_KEY), and
# that id is stored in every imported document (documents.source_id). Existing databases hold the id derived from
# "patroll:source:ietf_rfc"; another namespace would create a second, empty "IETF RFC Editor" source next to the
# first and split the library in two on the next import. The text names the old project on purpose.
LEGACY_SOURCE_NAMESPACE = "patroll:source:"


def _source_id(db: Database) -> str:
    row = db.query_one("SELECT source_id FROM sources WHERE name = ?", (SOURCE_NAME,))
    if row:
        return row["source_id"]
    source_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{LEGACY_SOURCE_NAMESPACE}{SOURCE_KEY}"))
    db.execute("INSERT OR IGNORE INTO sources (source_id, name, source_type, enabled, credibility_score) "
               "VALUES (?, ?, ?, 1, ?)", (source_id, SOURCE_NAME, SOURCE_TYPE, SOURCE_CREDIBILITY))
    return source_id


NUL_FLAG = "text normalised: NUL bytes removed"
FALLBACK_FLAG = "text decoded with fallback encoding: check the original"
FALLBACK_ENCODINGS = ("cp1252", "latin-1")  # tried in this order after UTF-8; latin-1 never fails


@dataclass
class TextFile:
    raw: bytes  # the original bytes (their SHA-256 is what is recorded)
    text: str  # decoded and normalised: what is stored, searched and quoted
    flags: list[str]
    decoded_with: Optional[str]  # None for UTF-8


def _read_text_file(path: Path, number: int, max_bytes: int,
                    max_nul_fraction: float = 0.3) -> tuple[Optional[TextFile], Optional[str]]:
    """(TextFile, None), or (None, reason) for a file that cannot be trusted.

    UTF-8 first, then cp1252, then latin-1 (flagged). NUL bytes are removed only when they are a small share of
    the file (padding after page breaks or at the end of the file, as in the real mirror); text that is mostly
    NUL (UTF-16, binary) is skipped.
    """
    try:
        size = path.stat().st_size
        if size > max_bytes:
            return None, f"file is {size} bytes, larger than the {max_bytes} byte limit"
        raw = path.read_bytes()
    except OSError as e:
        return None, f"file cannot be read: {e}"
    flags: list[str] = []
    body = raw
    if b"\x00" in raw:
        share = raw.count(0) / len(raw)
        if share > max_nul_fraction:
            return None, f"file contains NUL bytes ({share:.0%} of it): not padding, probably not ASCII text"
        body = raw.replace(b"\x00", b"")
        flags.append(NUL_FLAG)
    if not body.strip():
        return None, "file is empty" + (" (only NUL bytes)" if flags else "")
    decoded_with = None
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        for encoding in FALLBACK_ENCODINGS:
            try:
                text = body.decode(encoding)
                decoded_with = encoding
                break
            except UnicodeDecodeError:
                continue
        flags.append(FALLBACK_FLAG)
    return TextFile(raw, text, flags, decoded_with), None


def _normalise_title(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def check_header(text: str, number: int, title: str) -> tuple[str, str]:
    """("confirmed", "") when a header form names the number; ("title", flag) when no header states a number
    but the index title is at the top of the text; ("skip", reason) otherwise (a header stating another number
    is always a skip)."""
    head = text[:_HEADER_WINDOW]
    if number in {int(m) for m in re.findall(_FORMS, head, re.IGNORECASE)}:
        return "confirmed", ""
    stated = sorted({int(m) for m in re.findall(r"^[ \t]*" + _FORMS, head, re.IGNORECASE | re.MULTILINE)})
    if stated:
        return "skip", f"the header states RFC {', '.join(map(str, stated))}, not RFC {number}"
    wanted = _normalise_title(title)
    if (len(wanted.split()) >= _MIN_TITLE_WORDS
            and f" {wanted} " in f" {_normalise_title(text[:_TITLE_WINDOW])} "):
        return "title", TITLE_MATCH_FLAG
    return "skip", f"the header of rfc{number}.txt does not name RFC {number}, and the index title is not at its top"


def _availability_text(entry: RfcEntry) -> str:
    return f"RFC {entry.number} is dated {entry.date_text} in the RFC Editor index (month/year as published)"


def _metadata(entry: RfcEntry, page_problem: Optional[str], flags: Optional[list[str]] = None,
              decoded_with: Optional[str] = None) -> dict:
    meta = {"doc_type": "rfc", "library": "rfc", "rfc_number": entry.number, "status": entry.status,
            "obsoletes": entry.obsoletes, "obsoleted_by": entry.obsoleted_by,
            "updates": entry.updates, "updated_by": entry.updated_by}
    if page_problem:
        meta["page_map_problem"] = page_problem
    if decoded_with:
        meta["decoded_with"] = decoded_with
    if flags:
        meta["import_flags"] = list(flags)  # facts about the text a human must check; shown with the reference
    return meta


def _set_availability(db: Database, document_id: str, entry: RfcEntry) -> None:
    db.execute("DELETE FROM document_availability WHERE document_id = ? AND source = ?", (document_id, INDEX_SOURCE))
    if entry.date_text and parse_partial_date(entry.date_text) is not None:
        db.execute("INSERT INTO document_availability (document_id, kind, date_text, evidence_text, source) "
                   "VALUES (?, 'publication_record', ?, ?, ?)",
                   (document_id, entry.date_text, _availability_text(entry), INDEX_SOURCE))


# Tables of the retired contest pipeline that may still exist in an older database file. A library document that one
# of them refers to is never removed by an import. A fresh database has none of them, and then nothing can use it.
_USER_TABLES = ("candidates", "contest_documents")


def _in_use(db: Database, document_id: str) -> bool:
    for table in _USER_TABLES:  # constants, never external input
        exists = db.query_one("SELECT 1 AS x FROM sqlite_master WHERE type = 'table' AND name = ?", (table,))
        if exists and db.query_one(f"SELECT 1 AS x FROM {table} WHERE document_id = ? LIMIT 1", (document_id,)):
            return True
    return False


def _import_one(db: Database, source_id: str, entry: RfcEntry, path: Path, raw: bytes, text: str,
                root: Path, flags: Optional[list[str]] = None,
                decoded_with: Optional[str] = None, indexer: Optional[LibraryIndexer] = None) -> tuple[str, list[str]]:
    identifier = f"RFC {entry.number}"
    sha = hashlib.sha256(raw).hexdigest()
    notes: list[str] = list(flags or [])
    pages, labels, problem = build_rfc_pages(text)
    if problem:
        notes.append(f"page numbers unverified: {problem}")
    if entry.date_text is None:
        notes.append("the index gives no usable date: no public-availability evidence recorded")
    elif entry.month is None:
        notes.append("the index gives a year only: year precision")
    meta_json = json.dumps(_metadata(entry, problem, flags, decoded_with))
    existing = db.query("SELECT document_id, source_file_sha256 FROM documents "
                        "WHERE source_id = ? AND source_identifier = ? AND origin = 'library'",
                        (source_id, identifier))
    same = next((r for r in existing if r["source_file_sha256"] == sha), None)
    if same:
        old_title = db.query_one("SELECT title FROM documents WHERE document_id = ?", (same["document_id"],))["title"]
        if indexer is not None and old_title != entry.title:
            indexer.index_document(same["document_id"], entry.title, text)  # the title is part of the indexed text
        # the page map is derived from the text with the current builder, so it is refreshed together with the
        # problem note in the metadata; otherwise a builder fix would leave the stored map and the note disagreeing
        db.execute("UPDATE documents SET title = ?, authors_json = ?, metadata_json = ?, page_map_json = ?, "
                   "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE document_id = ?",
                   (entry.title, json.dumps(entry.authors), meta_json,
                    json.dumps(make_record(text, pages, KIND_RFC, labels)) if pages else None, same["document_id"]))
        _set_availability(db, same["document_id"], entry)
        return "unchanged", notes
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents (document_id, source_id, source_identifier, title, authors_json, content_hash, "
        "content_text, file_path, file_size_bytes, mime_type, page_map_json, source_file_sha256, metadata_json, "
        "origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'text/plain', ?, ?, ?, 'library')",
        (document_id, source_id, identifier, entry.title, json.dumps(entry.authors), sha256_text(text), text,
         path.relative_to(root).as_posix(), len(raw),
         json.dumps(make_record(text, pages, KIND_RFC, labels)) if pages else None, sha, meta_json))
    _set_availability(db, document_id, entry)
    if indexer is not None:
        indexer.index_document(document_id, entry.title, text)
    for old in existing:  # a changed file: the old row goes unless a contest already uses it
        if _in_use(db, old["document_id"]):
            notes.append("previous version kept: a contest uses it")
        else:
            db.execute("DELETE FROM documents WHERE document_id = ?", (old["document_id"],))
            if indexer is not None:
                indexer.removed = True
    return ("updated" if existing else "imported"), notes


def import_rfc_mirror(db: Database, mirror: Path, *, config: Optional[LibraryConfig] = None,
                      report_dir: Optional[Path] = None) -> ImportReport:
    """Import the RFC texts in `mirror` described by its rfc-index.xml. Returns (and writes) the report."""
    cfg = config or get_config().library
    try:
        root = Path(mirror).expanduser().resolve(strict=True)
    except OSError as e:
        raise LibraryImportError(f"mirror directory not found: {mirror} ({e.strerror})") from e
    if not root.is_dir():
        raise LibraryImportError(f"mirror is not a directory: {mirror}")
    index_path = root / INDEX_NAME
    try:
        resolved_index = index_path.resolve(strict=True)
        if not resolved_index.is_relative_to(root) or not resolved_index.is_file():
            raise LibraryImportError(f"{INDEX_NAME} is not a regular file inside the mirror")
        if resolved_index.stat().st_size > cfg.max_index_mb * 1024 * 1024:
            raise LibraryImportError(f"{INDEX_NAME} is larger than {cfg.max_index_mb} MB")
        raw_index = resolved_index.read_bytes()
    except FileNotFoundError as e:
        raise LibraryImportError(f"{INDEX_NAME} not found in the mirror: download it by hand next to the texts") from e
    except OSError as e:
        raise LibraryImportError(f"{INDEX_NAME} cannot be read: {e.strerror}") from e
    entries, not_issued, bad_entries = parse_rfc_index(raw_index)  # aborts here, before any write

    report = ImportReport(mirror=str(root), index_sha256=hashlib.sha256(raw_index).hexdigest(),
                          started_at=datetime.now(timezone.utc).isoformat(), bad_index_entries=bad_entries)

    def add(number: int, outcome: str, reason: str = "", notes: Optional[list[str]] = None) -> None:
        item = {"rfc": number, "outcome": outcome, "reason": reason}
        if notes:
            item["notes"] = notes
        report.entries.append(item)
        if reason and outcome.startswith("skipped"):
            logger.warning("RFC skipped", rfc=number, outcome=outcome, reason=reason)

    files: dict[int, Path] = {}
    unsafe: dict[int, str] = {}
    for name in sorted(os.listdir(root)):
        m = _FILE.match(name)
        if not m:
            continue
        number = int(m[1])
        path = root / name
        try:
            safe = path.resolve(strict=True).is_relative_to(root) and path.resolve().is_file()
        except OSError:
            safe = False
        if not safe:
            unsafe[number] = f"{name} is not a regular file inside the mirror (symlink or broken link)"
        elif number not in files or name == f"rfc{number}.txt":  # prefer the unpadded name
            files[number] = path

    source_id = _source_id(db)
    indexer = LibraryIndexer(db)
    max_bytes = cfg.max_file_mb * 1024 * 1024
    work: list[RfcEntry] = [entries[n] for n in sorted(entries)]
    for number in sorted(set(not_issued)):
        add(number, "not_issued", "the RFC Editor index lists this number as not issued")
    for i in range(0, len(work), cfg.batch_size):
        with db.transaction():
            for entry in work[i:i + cfg.batch_size]:
                n = entry.number
                if n in unsafe:
                    add(n, "skipped_unsafe_path", unsafe[n])
                    continue
                path = files.get(n)
                if path is None:
                    add(n, "skipped_missing_file", f"the index lists RFC {n} but rfc{n}.txt is not in the mirror")
                    continue
                tf, why = _read_text_file(path, n, max_bytes, cfg.max_nul_fraction)
                if why:
                    add(n, "skipped_garbled", why)
                    continue
                raw, text = tf.raw, tf.text
                verdict, detail = check_header(text, n, entry.title)
                if verdict == "skip":
                    add(n, "skipped_number_mismatch", detail)
                    continue
                try:
                    outcome, notes = _import_one(db, source_id, entry, path, raw, text, root,
                                                 tf.flags + ([detail] if verdict == "title" else []),
                                                 tf.decoded_with, indexer)
                except Exception as e:  # one document's failure is reported, never fatal to the run
                    logger.error("RFC import failed", rfc=n, error=str(e))
                    add(n, "skipped_error", f"could not be stored: {e}")
                    continue
                add(n, outcome, "", notes)
    for number in sorted(set(files) | set(unsafe)):
        if number in entries:
            continue
        if number in unsafe:
            add(number, "skipped_unsafe_path", unsafe[number])
        else:
            add(number, "skipped_not_in_index", f"{files[number].name} is not listed in {INDEX_NAME}")

    skipped_total = sum(1 for e in report.entries if e["outcome"].startswith("skipped"))
    indexer.finish(report.index_sha256, skipped_total, str(root))
    report.finished_at = datetime.now(timezone.utc).isoformat()
    for e in report.entries:
        report.counts[e["outcome"]] = report.counts.get(e["outcome"], 0) + 1
    report.entries.sort(key=lambda e: e["rfc"])
    out_dir = Path(report_dir) if report_dir else Path(get_config().storage.database_path).parent
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = out_dir / f"library_import_{stamp}.json"
    path.write_text(json.dumps(report.to_json(), indent=2), encoding="utf-8")
    report.report_path = str(path)
    return report
