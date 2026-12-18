"""Synthetic PDF fixtures: a two-column "patent" PDF with column and margin line
numbers, an "application" PDF with [NNNN] paragraphs. No library writes them:
the PDFs are assembled by hand (raw PDF objects)."""

from __future__ import annotations

from pathlib import Path

PAGE_W, PAGE_H = 612, 792
LINE_STEP = 10
TOP_Y = 700
LEFT_X, RIGHT_X, GUTTER_X = 78, 312, 300


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_positioned_pdf(pages: list[list[tuple]]) -> bytes:
    """pages -> items (x, y, font_size, text[, "F2"]), each drawn as one text line at that position; F1 is Helvetica,
    F2 Courier (fixed 0.6 em advance, for lines whose end must land at a known x)."""
    objs: list[bytes] = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    add(b"<< /Type /Catalog /Pages 2 0 R >>")
    pages_index = len(objs) + 1
    add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    font2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    kids = []
    for items in pages:
        ops = ["BT"]
        for item in items:
            x, y, size, text = item[:4]
            ops.append(f"/{item[4] if len(item) > 4 else 'F1'} {size} Tf 1 0 0 1 {x} {y} Tm ({_esc(text)}) Tj")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] /Contents {content} 0 R "
                        f"/Resources << /Font << /F1 {font} 0 R /F2 {font2} 0 R >> >> >>".encode()))
    objs[pages_index - 1] = (f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] "
                             f"/Count {len(kids)} >>").encode()
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# -- the synthetic granted patent ------------------------------------------------------------------------------
PATENT_FRONT = [
    "(12) United States Patent",
    "(10) Patent No.: US 9,999,321 B2",
    "(45) Date of Patent: Mar. 3, 2015",
    "(22) Filed: Jun. 1, 2012",
    "(60) Provisional application No. 61/111,111, filed on Jun. 9, 2011.",
    "(57) ABSTRACT",
    "A session ticket is encrypted by a server and stored by a client.",
    "5 Claims, 2 Drawing Sheets",
]

# 20 lines per column; line n has its text on the n-th row. Columns 1..4 (two per page).
PATENT_COLUMNS = {
    1: ["A session ticket carries the state of a", "secure session between a client and a",
        "server. The server encrypts the ticket", "under a key known only to the server and",
        "sends the ticket to the client after the", "handshake completes. The client stores",
        "the ticket in a non-", "volatile memory of the client device.",
        "When the client reconnects it presents", "the ticket together with a key estab-",
        "lishment message so that the server may", "resume the session without a full",
        "handshake. The beacon frame carries a", "sequence number and a short timestamp.",
        "A transmitter radiates the beacon frame", "every hundred milliseconds.",
        "The weather today is sunny with a light", "breeze from the north.",
        "Gardeners prefer loamy soil for tomatoes", "and peppers in the summer season."],
    2: ["The cache holds recent tickets for a", "bounded time. Expired tickets are",
        "removed by a background task that runs", "once per minute on the server.",
        "A replay filter rejects a ticket that", "was already presented to the server.",
        "The filter keeps a table of ticket", "identifiers in a hash table.",
        "In another embodiment the client sends", "an identity hint to the server.",
        "The server looks up the hint and picks", "the matching key from a key store.",
        "Rotation of keys is done every day to", "limit the exposure of a leaked key.",
        "The cooking time of the soup is forty", "minutes over a gentle flame.",
        "Fresh basil is added at the very end.", "Serve with warm bread.",
        "The recipe feeds four people and keeps", "well in a cold pantry."],
    3: ["A second embodiment uses a hardware", "security module to hold the key.",
        "The module performs the encryption and", "the decryption of the ticket itself.",
        "Requests to the module are authenticated", "with a shared secret.",
        "The module returns an error when the", "ticket fails the integrity check.",
        "An administrator may disable resumption", "for selected clients.",
        "Logs record every resumption attempt", "together with its outcome.",
        "The log is rotated when it exceeds a", "configured size.",
        "Roses need full sun and regular water", "during the dry months.",
        "Prune the stems in early spring.", "Mulch protects the roots.",
        "Compost improves the soil structure", "over several seasons."],
    4: ["Claims follow in the next column pair.", "This text is only filler for the test.",
        "The ticket may include an expiry time.", "The server rejects an expired ticket.",
        "The client discards a ticket after use.", "A new ticket is issued on resumption.",
        "Each new ticket replaces the old one.", "Old tickets cannot be presented again.",
        "The handshake is shortened because no", "public key operation is needed.",
        "This lowers the load on the server.", "It also lowers the latency for the client.",
        "Network traffic is reduced as well.", "Fewer round trips are required.",
        "The cat sat on the warm windowsill.", "It watched the birds in the garden.",
        "Rain fell softly through the evening.", "The street lamps came on one by one.",
        "A quiet night followed the long day.", "Nobody was awake to see the dawn."],
}


def patent_pdf_bytes(columns: dict[int, list[str]] | None = None, margin_numbers: bool = True,
                     merged: tuple[int, ...] = ()) -> bytes:
    """merged: margin numbers (of the left column's page) drawn the way a scan's text layer often has them: stuck to
    the end of the left text line, followed by a space character, instead of as a separate gutter item."""
    cols = columns or PATENT_COLUMNS
    front = [(79, 700 - i * 14, 10, t) for i, t in enumerate(PATENT_FRONT)]
    pages = [front]
    nums = sorted(cols)
    for a in range(0, len(nums), 2):
        items: list[tuple[float, float, float, str]] = [(261, 735, 10, "US 9,999,321 B2")]
        for side, n in zip((LEFT_X, RIGHT_X), nums[a:a + 2]):
            items.append((side + 106 if side == LEFT_X else side + 108, 722, 10, str(n)))
            for i, text in enumerate(cols[n]):
                items.append((side, TOP_Y - i * LINE_STEP, 10, text))
        if margin_numbers:
            for ln in range(5, 21, 5):
                y = TOP_Y - (ln - 1) * LINE_STEP
                if ln in merged:  # Courier 8: 4.8 pt per character, so the digits land at x = 78 + 4.8 * 46 = 298.8
                    items = [i for i in items if not (i[0] == LEFT_X and i[1] == y)]
                    items.append((LEFT_X, y, 8, "x" * 43 + "-  " + str(ln) + " ", "F2"))
                else:
                    items.append((GUTTER_X, y, 8, str(ln)))
        pages.append(items)
    return make_positioned_pdf(pages)


# -- the synthetic application ---------------------------------------------------------------------------------
APP_FRONT = [
    "(19) United States",
    "(12) Patent Application Publication",
    "(10) Pub. No.: US 2018/0111555 A1",
    "(30) Foreign Application Priority Data",
    "Sep. 10, 2013 (JP) ........ 2013-187501",
    "(22) PCT Filed: Jul. 23, 2014",
    "(57) ABSTRACT",
    "A diagnostic system selects a program",
    "for a model of the device.",
]

# (column, [(paragraph number or None, line text)])
APP_LEFT = [
    "[0001] The present invention relates to a",
    "diagnostic system for an air conditioner.",
    "[0002] A mobile terminal receives operation",
    "data and model data from the unit and sends",
    "the data to a maintenance server.",
    "[0003] The server selects a diagnostic program",
    "corresponding to the model data.",
]
APP_RIGHT = [
    "[0004] The result is returned to the terminal",
    "and displayed on its screen.",
    "[0005] The terminal may download the program",
    "and diagnose the unit locally.",
    "[0006] Bananas are rich in potassium and",
    "grow in warm humid regions.",
]
APP_CLAIMS_LEFT = [
    "What is claimed is:",
    "1. A diagnostic system comprising a server",
    "that stores a plurality of programs.",
    "2. The system of claim 1, wherein the",
    "terminal downloads a selected program.",
]


def application_pdf_bytes(paragraphs: bool = True, ocr_markers: bool = False) -> bytes:
    """ocr_markers: paragraph numbers as a scan's text layer gives them ("0.002", "0005.") instead of "[0002]"."""
    front = [(79, 700 - i * 14, 10, t) for i, t in enumerate(APP_FRONT)]
    body: list[tuple[float, float, float, str]] = []
    left = APP_LEFT if paragraphs else [t.split("] ", 1)[-1] for t in APP_LEFT]
    right = APP_RIGHT if paragraphs else [t.split("] ", 1)[-1] for t in APP_RIGHT]
    if ocr_markers:
        left = [t.replace("[0002]", "0.002").replace("[0003]", "0003.") for t in left]
        right = [t.replace("[0005]", "0.005") for t in right]
    for i, t in enumerate(left):
        body.append((LEFT_X, TOP_Y - i * 12, 10, t))
    for i, t in enumerate(right):
        body.append((RIGHT_X, TOP_Y - i * 12, 10, t))
    claims = [(LEFT_X, TOP_Y - i * 12, 10, t) for i, t in enumerate(APP_CLAIMS_LEFT)]
    return make_positioned_pdf([front, body, claims])


# A granted-patent front page in two columns: bibliographic data at the left, related-application data at the right,
# the provisional date wrapped over two lines and printed without a space after the month ("Jun.9").
TWO_COLUMN_FRONT_LEFT = [
    "(12) United States Patent", "(10) Patent No.: US 9,999,321 B2", "(45) Date of Patent: Mar. 3, 2015",
    "(22) Filed: Jun. 1, 2012", "(60) Provisional application No.", "61/111,111, filed on Jun.9,", "2011.",
    "(51) Int. Cl.", "G06F 1/00",
]
TWO_COLUMN_FRONT_RIGHT = [
    "(65) Prior Publication Data", "US 2013/0000001 A1  Apr. 16, 2013", "Related U.S. Application Data",
    "(63) Continuation of application", "filed on Oct. 31, 2007.", "(57) ABSTRACT", "A ticket is stored.",
    "5 Claims, 2 Drawing Sheets",
]


def patent_pdf_two_column_front() -> bytes:
    left = [(LEFT_X, 700 - i * 12, 10, t) for i, t in enumerate(TWO_COLUMN_FRONT_LEFT)]
    right = [(RIGHT_X, 700 - i * 12, 10, t) for i, t in enumerate(TWO_COLUMN_FRONT_RIGHT)]
    # the continuation line sits at the same height as the wrapped provisional date, as in a real front page
    return make_positioned_pdf([left + right])


# -- plain text-layer PDFs (one text block per page) ---------------------------------------------------------
def make_pdf(pages: list[list[str]]) -> bytes:
    """A PDF with one page per list of text lines (Helvetica 12, one line per row)."""
    objs: list[bytes] = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    add(b"<< /Type /Catalog /Pages 2 0 R >>")                      # 1
    kids_placeholder = len(objs) + 1                                # 2: Pages, filled below
    add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")  # 3
    kids = []
    for lines in pages:
        ops = ["BT", "/F1 12 Tf", "72 720 Td", "16 TL"]
        for line in lines:
            esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({esc}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        page = add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R "
                   f"/Resources << /Font << /F1 {font} 0 R >> >> >>".encode())
        kids.append(page)
    objs[kids_placeholder - 1] = (f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] "
                                  f"/Count {len(kids)} >>").encode()
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


THREE_PAGES = [
    ["Page one introduces the beacon frame and the session ticket.",
     "The ticket is encrypted under a key known only to the server."],
    ["Page two describes resumption of the session without a full handshake.",
     "The client presents the ticket and the server decrypts it."],
    ["Page three lists alternative embodiments and the final remarks."],
]
