# patent-toolkit

Small building blocks for checking quotations against source documents and locating them. Everything runs locally and
offline; no network access is needed or made. The Python import package is `toolkit`.

| Package | What it does |
|---|---|
| `toolkit.quoteverify` | Checks that a quotation really appears in a document. Exact match (SHA-256 of the text plus character offsets) first, then an OCR-tolerant match that is always labelled as tolerant (`ReferenceText.find` / `find_tolerant`) |
| `toolkit.safemd` | Renders untrusted text as inert Markdown (`md_inline`, `md_fence`, `md_code`) so document text cannot inject formatting or links |
| `toolkit.pdflocate` | Reads a patent PDF: text, SHA-256, page map, column/line map for granted patents, `[NNNN]` paragraph map for applications, front-page dates. If the numbers on the page cannot be trusted it reports "location map unavailable" instead of guessing |
| `toolkit.rfclib` | Local RFC library: imports a mirror you downloaded yourself (`rfc-index.xml` + `rfcNNNN.txt`) into SQLite, builds a BM25 index, searches it, and gives page and section locators |
| `toolkit.common` | Configuration, the offline guard, and security helpers (path safety, input sanitising, redirect-safe HTTP client, document size limits) |

## The RFC library is local and offline

`toolkit.rfclib` never downloads anything. You put the RFC mirror in a directory yourself and import it:

```python
from pathlib import Path
from toolkit.rfclib.db import Database
from toolkit.rfclib.rfc_import import import_rfc_mirror

db = Database(Path("data/library.db"))
import_rfc_mirror(db, Path("/path/to/rfc-mirror"), report_dir=Path("data/reports"))
```

Search an existing library (opened read-only, which never writes and refuses a database with a different schema):

```python
from toolkit.common.config import get_config
from toolkit.rfclib.search import LibrarySearcher
from toolkit.rfclib.tokenizer import BM25Parameters

db = Database(Path("data/library.db"), read_only=True)
hits = LibrarySearcher(db, BM25Parameters(), get_config().library).search("session ticket", cutoff=None, limit=10)
```

The database location is the `storage.database_path` setting. `data/`, `contests/`, `incoming/`, `build/` and
`mirrors/` are git-ignored, and a test fails if anything under them is tracked.

## Run the tests

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

The suite is offline (sockets are blocked) and uses only synthetic fixtures. One test is skipped unless you point
`TOOLKIT_REAL_DB` at a library database file.

## Legacy names

Some identifiers keep the name of an older project for compatibility with existing databases: the `PATROLL_*`
environment variables, the `data/patroll.db` default path, and the `LEGACY_*` constants. They must not be renamed, or
existing databases and indexes go stale.

## More

Rules for working on this code: `docs/ENGINEERING_RULES.md`. Threat model: `SECURITY.md`. Known limits:
`docs/LIMITATIONS.md`. Licence: MIT (`LICENSE`).
