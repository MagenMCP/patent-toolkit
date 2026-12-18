# Engineering rules

Distilled from the PATROLL project's CLAUDE.md. They apply to every change in this repository.

## 1. FAIL CLOSED

When data needed for a decision is missing, unparseable, empty or inconsistent, the code must stop, flag
"needs human review", or refuse. It must never proceed as if the data were fine. Examples already in the code:
a page map that does not match its text is invalid (no page is shown); a PDF whose margin numbers are not
trustworthy yields "location map unavailable", never a guessed line number; an unreadable configuration means
offline; a stale library index refuses to search.

## 2. Test first

Write the failing test, then the code. One commit per item. The pass count never goes down. A test is never
rewritten or weakened to make it pass: if a test and the code disagree, decide which is wrong and say so.

## 3. Review checklist

Correctness
- External input is validated (Pydantic or explicit checks).
- Multi-step database work runs in one `Database.transaction()`.
- Derived data (maps, indexes) is fingerprinted with what it was built from.
- Tolerant matching says which tier matched; tolerance is never silent.

Security
- Paths: `Path(user_input).resolve().is_relative_to(base)`.
- No `eval`/`exec`/`shell=True` on external data; HTML/PDF parsing in try/except with size limits.
- Untrusted text reaches Markdown only through `toolkit.safemd`, and quotations reach a model byte for byte.
- TLS verification on; offline by default.

Maintainability
- One responsibility per module; configuration in `toolkit/common/data/defaults.yaml`, not magic constants.
- Custom exceptions for domain errors; type hints on public APIs.

Testing
- Unit tests use synthetic fixtures and no network (sockets are blocked in `tests/toolkit/conftest.py`).
- Real data (`data/patroll.db`) is only ever opened read-only (`Database(path, read_only=True)`); the opt-in test
  `TOOLKIT_REAL_DB=data/patroll.db pytest tests/toolkit/rfclib/test_real_library.py` does exactly that.

## 4. Legacy identifiers

`LEGACY_TOKENIZER_ID` ("patroll-tokenize-v1") and `LEGACY_SOURCE_NAMESPACE` ("patroll:source:") are stored in existing
databases. They must not change, or existing indexes go stale and the RFC source splits in two. Tests pin them.

## 5. Handoff

Before finishing a task: run `pytest`, update README.md if behaviour or layout changed, note unverified assumptions and
known limitations in docs/LIMITATIONS.md.
