"""Patent PDF import: text, document kind, and the location maps a Pearl citation needs.

A granted US patent is cited as "Col. 16, Lns. 54 - 60" (column number at the top of each text column, a margin
number every five lines); a US application as "[0054]" (paragraph numbers). This module reads the PDF page by page
with pdfminer layout coordinates and builds

  * the page map (see toolkit.pdflocate.pagemap),
  * granted patents: a column map (column number -> text range) and a line map (every text line -> its line number,
    interpolated from the margin numbers of its page),
  * applications: a paragraph map ([NNNN] -> text range),
  * the abstract and the claims (for "(074, Abstract)" and "(074, Claim 3)"),
  * the priority dates printed on the front page, where parseable.

FAIL CLOSED: a map that cannot be built reliably is recorded as unavailable, with the reason, and no location is
ever inferred from it. Text, SHA-256 and the maps are stored as one JSON record by `store_record`.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from toolkit.common.security import DocumentParserSafety
from toolkit.pdflocate.pagemap import KIND_PDF, make_record
from toolkit.pdflocate.rules import LocateRules
from toolkit.quoteverify.quotes import sha256_text

KIND_GRANTED = "granted_patent"
KIND_APPLICATION = "application"
KIND_UNKNOWN = "unknown"

MAX_PAGES = 600
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s*(\d{1,2}),?\s*((?:19|20)\d{2})\b",
                   re.IGNORECASE)
_ISO_DATE = re.compile(r"\b((?:19|20)\d{2})-(\d{2})-(\d{2})\b")
# "[0054]", "0054", "0054." and the scan's "0.054" (a stray dot after the first digit)
_PARA = re.compile(r"^\s*\[?\s*(\d)\.?(\d{3})\s*\]?\.?(?=\s|$)")
_CLAIMS_HEAD = re.compile(r"(?:what\s+is\s+claimed\s+is|(?:we|i)\s+claim|(?:the\s+)?invention\s+claimed\s+is|"
                          r"claimed\s+is)\s*:", re.IGNORECASE)
_CLAIM_NO = re.compile(r"^\s*(\d{1,3})\s*\.\s+(?=\S)")
_ABSTRACT = re.compile(r"\bABSTRACT\b")
_ABSTRACT_END = re.compile(r"\d+\s+Claims?,\s*\d+\s+Drawing\s+Sheets?", re.IGNORECASE)


class PatentPdfError(ValueError):
    """The PDF cannot be read as a patent document."""


@dataclass
class _Line:
    x0: float
    x1: float
    y0: float
    y1: float
    text: str

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class ReferenceDoc:
    kind: str
    text: str
    sha256: str  # of the PDF file
    text_sha256: str
    pages: list[tuple[int, int, int]]
    # column number -> (start, end) of its text; a column that could not be trusted is absent
    columns: dict[int, tuple[int, int]] = field(default_factory=dict)
    # one entry per text line of a column page: (start, end, column number, line number or None)
    lines: list[tuple[int, int, int, Optional[int]]] = field(default_factory=list)
    paragraphs: dict[int, tuple[int, int]] = field(default_factory=dict)
    abstract: Optional[tuple[int, int]] = None
    claims: dict[int, tuple[int, int]] = field(default_factory=dict)
    priority_dates: list[str] = field(default_factory=list)  # ISO dates read from the front page
    priority_source: str = ""
    notes: list[str] = field(default_factory=list)  # why a map is unavailable (never empty when one is)

    @property
    def location_map_available(self) -> bool:
        if self.kind == KIND_GRANTED:
            return bool(self.columns)
        if self.kind == KIND_APPLICATION:
            return bool(self.paragraphs)
        return False

    @property
    def location_status(self) -> str:
        return "available" if self.location_map_available else "location map unavailable"

    def to_record(self) -> dict[str, Any]:
        rec = {
            "version": 1, "kind": self.kind, "pdf_sha256": self.sha256, "text_sha256": self.text_sha256,
            "text": self.text, "page_map": make_record(self.text, self.pages, KIND_PDF),
            "location_status": self.location_status, "notes": self.notes,
            "columns": {str(k): list(v) for k, v in self.columns.items()},
            "lines": [list(x) for x in self.lines],
            "paragraphs": {str(k): list(v) for k, v in self.paragraphs.items()},
            "abstract": list(self.abstract) if self.abstract else None,
            "claims": {str(k): list(v) for k, v in self.claims.items()},
            "priority_dates": self.priority_dates, "priority_source": self.priority_source,
        }
        return rec


# --------------------------------------------------------------------------------------------------------------
# Layout extraction
# --------------------------------------------------------------------------------------------------------------

def _flatten_lines(obj: Any, out: list[_Line]) -> None:
    from pdfminer.layout import LTChar, LTTextLine
    if isinstance(obj, LTTextLine):
        # a text line that crosses the gutter is cut there: the margin number must not stick to a text line
        chars = [c for c in obj if isinstance(c, LTChar)]
        text = obj.get_text().replace("\n", "")
        if text.strip():
            out.append(_Line(obj.x0, obj.x1, obj.y0, obj.y1, text.strip()))
            out[-1].__dict__["chars"] = chars
    elif hasattr(obj, "__iter__"):
        for child in obj:
            _flatten_lines(child, out)


def _split_gutter(lines: list[_Line], split: float, band: float) -> list[_Line]:
    """Cut a margin number off a text line it was merged with. A line that has text on both sides of the gutter band
    is a running header or a spanning line and stays whole."""
    result: list[_Line] = []
    for ln in lines:
        chars = ln.__dict__.get("chars") or []
        groups: tuple[list, list, list] = ([], [], [])
        for c in chars:
            xc = (c.x0 + c.x1) / 2
            groups[0 if xc < split - band else 1 if xc <= split + band else 2].append(c)
        left, mid, right = groups
        # the margin number often comes with a trailing space character: spaces do not count against "digits only"
        digits_only = any(c.get_text().isdigit() for c in mid) and \
            all(c.get_text().isdigit() or c.get_text().isspace() for c in mid)
        if len(chars) > 1 and digits_only and bool(left) != bool(right):
            for group in (left, mid, right):
                if group:
                    result.append(_Line(min(c.x0 for c in group), max(c.x1 for c in group),
                                        min(c.y0 for c in group), max(c.y1 for c in group),
                                        "".join(c.get_text() for c in group).strip()))
        else:
            result.append(ln)
    return result


@dataclass
class _Page:
    number: int
    height: float
    cols: dict[str, list[_Line]]  # "left" / "right" text lines, top to bottom
    other: list[_Line]  # spanning lines, top to bottom
    markers: list[tuple[int, float]]  # (margin number, y centre)
    colnums: dict[str, Optional[int]]
    header_band: list[_Line]


def _read_pages(path: Path, rules: LocateRules, header_band_pt: float) -> list[_Page]:
    try:
        from pdfminer.high_level import extract_pages
        from pdfminer.layout import LAParams
    except ImportError as e:  # pragma: no cover
        raise PatentPdfError("pdfminer.six is not installed") from e
    laparams = LAParams(all_texts=True, detect_vertical=False, char_margin=2.0, line_margin=0.3, boxes_flow=None)
    pages: list[_Page] = []
    for number, layout in enumerate(extract_pages(str(path), laparams=laparams), 1):
        if number > MAX_PAGES:
            raise PatentPdfError(f"more than {MAX_PAGES} pages")
        width, height = layout.width, layout.height
        split = width / 2
        raw: list[_Line] = []
        _flatten_lines(layout, raw)
        lines = _split_gutter(raw, split, 8.0)
        cols: dict[str, list[_Line]] = {"left": [], "right": []}
        other: list[_Line] = []
        header: list[_Line] = []
        markers: list[tuple[int, float]] = []
        colnums: dict[str, Optional[int]] = {"left": None, "right": None}
        for ln in lines:
            if abs(ln.xc - split) <= 10 and re.fullmatch(r"\d{1,2}", ln.text) and int(ln.text) % 5 == 0:
                markers.append((int(ln.text), ln.yc))
            elif ln.x0 < split - 15 and ln.x1 > split + 15:
                (header if number > 1 and ln.y0 >= height - header_band_pt else other).append(ln)
            else:
                cols["left" if ln.xc < split else "right"].append(ln)
        for side in ("left", "right"):
            ordered = sorted(cols[side], key=lambda l: -l.yc)
            # the column number is the first line of the column, a bare number above all its text
            if number > 1 and len(ordered) > 8 and re.fullmatch(r"\d{1,3}\.?", ordered[0].text) \
                    and ordered[0].yc - ordered[1].yc > 0:
                colnums[side] = int(ordered[0].text.rstrip("."))
                header.append(ordered[0])
                cols[side] = ordered[1:]
            if number > 1:
                moved = [l for l in cols[side] if l.y0 >= height - header_band_pt]
                header += moved
                cols[side] = [l for l in cols[side] if l.y0 < height - header_band_pt]
        for k in cols:
            cols[k].sort(key=lambda l: -l.yc)
        other.sort(key=lambda l: -l.yc)
        pages.append(_Page(number, height, cols, other, sorted(markers, key=lambda m: -m[1]), colnums, header))
    if not pages:
        raise PatentPdfError("the PDF has no pages")
    return pages


# --------------------------------------------------------------------------------------------------------------
# Line numbers from the margin numbers of a page
# --------------------------------------------------------------------------------------------------------------

def _line_fit(markers: list[tuple[int, float]], rules: LocateRules) -> Optional[tuple[float, float]]:
    """(slope, intercept) of line number against y, or None when the margin numbers are not trustworthy."""
    if len(markers) < rules.min_margin_numbers:
        return None
    values = [m[0] for m in markers]
    if any(b <= a for a, b in zip(values, values[1:])):
        return None  # must increase strictly down the page
    ys = [m[1] for m in markers]
    n = len(markers)
    my, mv = sum(ys) / n, sum(values) / n
    var = sum((y - my) ** 2 for y in ys)
    if var == 0:
        return None
    slope = sum((y - my) * (v - mv) for y, v in zip(ys, values)) / var
    if slope >= 0:
        return None
    intercept = mv - slope * my
    if max(abs(v - (slope * y + intercept)) for v, y in zip(values, ys)) > 0.75:
        return None  # uneven margin numbers (a misread digit, a skewed scan)
    return slope, intercept


# --------------------------------------------------------------------------------------------------------------
# Building the document
# --------------------------------------------------------------------------------------------------------------

def _front_kind(front_text: str) -> str:
    if re.search(r"Patent\s+Application\s+Publication|Pub\.\s*No\.", front_text, re.IGNORECASE):
        return KIND_APPLICATION
    if re.search(r"Date\s+of\s+Patent|Patent\s+No\.|United\s+States\s+Patent\b", front_text, re.IGNORECASE):
        return KIND_GRANTED
    return KIND_UNKNOWN


def _dates_in(segment: str) -> list[str]:
    found = []
    for m in _DATE.finditer(segment):
        found.append(f"{int(m.group(3)):04d}-{_MONTHS[m.group(1)[:3].lower()]:02d}-{int(m.group(2)):02d}")
    for m in _ISO_DATE.finditer(segment):
        y, mo, d = (int(g) for g in m.groups())
        if 1 <= mo <= 12 and 1 <= d <= 31:
            found.append(f"{y:04d}-{mo:02d}-{d:02d}")
    return found


_FIELD_LABELS = {
    "60": "(60) provisional application", "30": "(30) foreign application priority data",
    "62": "(62) division of application", "63": "(63) continuation / continuation-in-part",
    "64": "(64) related application", "22": "(22) filing date (no priority claim found)",
}


def front_page_priority(front_text: str) -> tuple[list[str], str]:
    """The earliest priority date printed on the front page, with the field it comes from. A (60) provisional or
    (30) foreign priority date is preferred; otherwise (62)-(64); with no priority claim the (22) filing date, said
    as such. Field (65), the prior publication, is not a priority. `front_text` must be in reading order (left column
    before right). Unparseable -> ([], reason)."""
    by_field: dict[str, list[str]] = {}
    for part in re.split(r"(?=\(\d{2}\)(?:\s|$))", front_text):
        m = re.match(r"\((\d{2})\)(?:\s|$)", part)
        if m and m.group(1) in _FIELD_LABELS:
            by_field.setdefault(m.group(1), []).extend(_dates_in(part))
    for group in (("60", "30"), ("62", "63", "64"), ("22",)):
        dated = [(d, f) for f in group for d in by_field.get(f, [])]
        if dated:
            earliest, source_field = min(dated)
            others = sorted({d for d, _ in dated})
            return [earliest] + [d for d in others if d != earliest], \
                f"front page field {_FIELD_LABELS[source_field]}: {earliest}"
    return [], "no date parseable on the front page"


def _page_text(page: _Page, lines_out: list[tuple[int, int, int, Optional[int]]], base: int,
               fit: Optional[tuple[float, float]], numbers: dict[str, Optional[int]]) -> str:
    parts: list[str] = []
    pos = base
    for ln in page.other:
        parts.append(ln.text + "\n")
        pos += len(ln.text) + 1
    for side in ("left", "right"):
        for ln in page.cols[side]:
            start = pos
            parts.append(ln.text + "\n")
            pos += len(ln.text) + 1
            if numbers.get(side) is not None:
                ln_no: Optional[int] = None
                if fit is not None:
                    est = fit[0] * ln.yc + fit[1]
                    ln_no = int(round(est))
                lines_out.append((start, pos - 1, int(numbers[side]), ln_no))  # type: ignore[arg-type]
    return "".join(parts)


def _column_pages(pages: list[_Page]) -> list[_Page]:
    return [p for p in pages[1:] if len(p.cols["left"]) >= 8 and len(p.cols["right"]) >= 8]


def import_pdf(path: Path, rules: Optional[LocateRules] = None) -> ReferenceDoc:
    """Read a patent PDF. Raises PatentPdfError for an unreadable file; an unreliable map is a note, not an error."""
    rules = rules or LocateRules()
    path = Path(path)
    try:
        DocumentParserSafety.validate_pdf(path)
        raw_bytes = path.read_bytes()
        pages = _read_pages(path, rules, rules.page_header_band_pt)
    except PatentPdfError:
        raise
    except Exception as e:  # unreadable or hostile PDF: a refusal, not a crash
        raise PatentPdfError(f"the PDF could not be read: {e}") from e
    sha = hashlib.sha256(raw_bytes).hexdigest()

    front = pages[0]
    front_lines = sorted(front.other + front.cols["left"] + front.cols["right"], key=lambda l: -l.yc)
    front_text = "\n".join(l.text for l in front_lines)
    declared = _front_kind(front_text)
    notes: list[str] = []

    # --- the text, page by page, and (granted) the column / line maps ---
    col_pages = _column_pages(pages)
    chosen: dict[int, dict[str, Optional[int]]] = {}  # page number -> trusted column numbers
    if declared == KIND_GRANTED:
        chosen, col_notes = _trusted_column_numbers(col_pages, rules)
        notes += col_notes
    parts: list[str] = []
    page_ranges: list[tuple[int, int, int]] = []
    lines_map: list[tuple[int, int, int, Optional[int]]] = []
    total = 0
    page_line_ok: dict[int, bool] = {}
    for page in pages:
        fit = _line_fit(page.markers, rules) if page.number in chosen else None
        if page.number in chosen:
            page_line_ok[page.number] = fit is not None
        text = _page_text(page, lines_map, total, fit, chosen.get(page.number, {}))
        if total + len(text) > DocumentParserSafety.MAX_TEXT_SIZE:
            notes.append("text cut at the size limit; later pages are not in the map")
            break
        page_ranges.append((page.number, total, total + len(text)))
        parts.append(text)
        total += len(text)
    text = "".join(parts)

    doc = ReferenceDoc(kind=declared, text=text, sha256=sha, text_sha256=sha256_text(text), pages=page_ranges,
                       notes=notes)
    doc.priority_dates, doc.priority_source = front_page_priority(doc.text[:page_ranges[0][2]])

    if declared == KIND_GRANTED:
        _build_columns(doc, lines_map, chosen, page_line_ok, col_pages)
    elif declared == KIND_APPLICATION:
        _build_paragraphs(doc, rules)
    else:
        doc.notes.append("document kind not recognised from the front page: no location map built")
    if not doc.location_map_available and not any("unavailable" in n for n in doc.notes):
        doc.notes.append("location map unavailable")
    _build_abstract_and_claims(doc, front_text)
    return doc


def _trusted_column_numbers(col_pages: list[_Page], rules: LocateRules) -> tuple[dict, list[str]]:
    """Column pages are consecutive, so the k-th one carries columns s+2k, s+2k+1. The start s is the most common
    value of (left number - 2k); pages that disagree are not mapped (and said so)."""
    notes: list[str] = []
    if not col_pages:
        return {}, ["column map unavailable: no two-column text pages found"]
    votes: dict[int, int] = {}
    for k, p in enumerate(col_pages):
        left, right = p.colnums["left"], p.colnums["right"]
        if left is not None and right is not None and right != left + 1:
            continue  # contradicting readings vote for nothing
        first = left if left is not None else (right - 1 if right is not None else None)
        if first is not None:
            votes[first - 2 * k] = votes.get(first - 2 * k, 0) + 1
    if not votes:
        return {}, ["column map unavailable: no page with readable column numbers"]
    start, count = max(votes.items(), key=lambda kv: kv[1])
    if count < max(2, 0.6 * len(col_pages)) and len(col_pages) > 1:
        return {}, [f"column map unavailable: column numbers are inconsistent ({count} of {len(col_pages)} "
                    "pages agree)"]
    chosen: dict[int, dict[str, Optional[int]]] = {}
    for k, p in enumerate(col_pages):
        want = start + 2 * k
        left, right = p.colnums["left"], p.colnums["right"]
        fits = (left in (None, want)) and (right in (None, want + 1)) and not (left is None and right is None)
        if fits:
            chosen[p.number] = {"left": want, "right": want + 1}
            if left is None or right is None:
                notes.append(f"PDF page {p.number}: only one column number is readable ({left}/{right}); the other "
                             f"follows the sequence ({want}/{want + 1})")
        elif chosen or left is not None or right is not None:  # unreadable pages before the first column are drawings
            notes.append(f"PDF page {p.number}: column numbers {left}/{right} do not fit the sequence "
                         f"(expected {want}/{want + 1}); its columns are not mapped")
    return chosen, notes


def _build_columns(doc: ReferenceDoc, lines_map: list, chosen: dict, page_line_ok: dict, col_pages: list) -> None:
    if not chosen:
        return
    by_col: dict[int, list[tuple[int, int, int, Optional[int]]]] = {}
    for rec in lines_map:
        by_col.setdefault(rec[2], []).append(rec)
    for col, recs in by_col.items():
        doc.columns[col] = (recs[0][0], recs[-1][1])
    unnumbered = sorted(p for p, ok in page_line_ok.items() if not ok)
    if unnumbered:
        doc.notes.append("line map unavailable on PDF pages " + ", ".join(str(p) for p in unnumbered) +
                         " (margin line numbers missing or inconsistent); citations there are checked by column only")
    # a duplicated line number inside a column means the margin numbers are not trustworthy there
    for col, recs in by_col.items():
        numbers = [r[3] for r in recs if r[3] is not None]
        if numbers and (len(set(numbers)) < len(numbers) * 0.8 or min(numbers) < 1 or max(numbers) > 80):
            doc.notes.append(f"column {col}: line numbers inconsistent; checked by column only")
            recs[:] = [(s, e, c, None) for s, e, c, _ in recs]
    doc.lines = [r for recs in by_col.values() for r in recs]
    doc.lines.sort()
    if not any(r[3] is not None for r in doc.lines):
        doc.notes.append("line map unavailable: no page has usable margin line numbers")


def _line_starts(text: str) -> list[tuple[int, int]]:
    out, pos = [], 0
    for ln in text.split("\n"):
        out.append((pos, pos + len(ln)))
        pos += len(ln) + 1
    return out


def _build_paragraphs(doc: ReferenceDoc, rules: LocateRules) -> None:
    cands = []
    for start, end in _line_starts(doc.text):
        m = _PARA.match(doc.text[start:end])
        if m:
            cands.append((int(m.group(1) + m.group(2)), start))
    chain: list[tuple[int, int]] = []
    for number, start in cands:
        if not chain:
            if 1 <= number <= 5:
                chain.append((number, start))
        elif chain[-1][0] < number <= chain[-1][0] + 3:  # a missed paragraph is allowed, a jump or repeat is not
            chain.append((number, start))
    if len(chain) < 3:
        doc.notes.append("paragraph map unavailable: fewer than 3 consecutive paragraph numbers found")
        return
    span = chain[-1][0] - chain[0][0] + 1
    if len(chain) / span < rules.min_paragraph_coverage:
        doc.notes.append(f"paragraph map unavailable: only {len(chain)} of {span} paragraph numbers found in order")
        return
    claims_at = _CLAIMS_HEAD.search(doc.text)
    end_all = claims_at.start() if claims_at and claims_at.start() > chain[-1][1] else len(doc.text)
    for i, (number, start) in enumerate(chain):
        doc.paragraphs[number] = (start, chain[i + 1][1] if i + 1 < len(chain) else end_all)
    missing = sorted(set(range(chain[0][0], chain[-1][0] + 1)) - set(doc.paragraphs))
    if missing:
        doc.notes.append("paragraph numbers not found in the text: " + ", ".join(f"[{n:04d}]" for n in missing))


def _build_abstract_and_claims(doc: ReferenceDoc, front_text: str) -> None:
    first_end = doc.pages[0][2] if doc.pages else 0
    m = _ABSTRACT.search(doc.text[:first_end])
    if m:
        end = first_end
        e = _ABSTRACT_END.search(doc.text, m.end(), first_end)
        if e:
            end = e.start()
        doc.abstract = (m.end(), end)
    head = None
    for h in _CLAIMS_HEAD.finditer(doc.text):
        head = h  # the last occurrence is the claims section ("as claimed is:" can occur earlier)
    if head is None:
        return
    region_start = head.end()
    expected, marks = 1, []
    for start, end in _line_starts(doc.text):
        if start < region_start:
            continue
        m2 = _CLAIM_NO.match(doc.text[start:end])
        if m2 and int(m2.group(1)) == expected:
            marks.append((expected, start))
            expected += 1
    for i, (n, s) in enumerate(marks):
        doc.claims[n] = (s, marks[i + 1][1] if i + 1 < len(marks) else len(doc.text))


def store_record(doc: ReferenceDoc, label: str, source_pdf: Path, out_dir: Path) -> Path:
    """Write <out_dir>/<label>.json (text, SHA-256, maps) and keep a copy of the PDF next to it."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", label):
        raise PatentPdfError("label must be 1-32 characters: letters, digits, '-' or '_'")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = (out_dir / f"{label}.json").resolve()
    if not target.is_relative_to(out_dir.resolve()):
        raise PatentPdfError("label escapes the store directory")
    rec = doc.to_record()
    rec["label"] = label
    rec["source_file"] = Path(source_pdf).name
    pdf_copy = out_dir / f"{label}.pdf"
    pdf_copy.write_bytes(Path(source_pdf).read_bytes())
    target.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return target
