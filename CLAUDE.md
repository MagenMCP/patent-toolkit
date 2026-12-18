# CLAUDE.md

This repository is `toolkit`: offline building blocks (quote verification, safe Markdown, PDF locators, local RFC
library).

Read `docs/ENGINEERING_RULES.md` and `SECURITY.md` before changing code. The binding ones:

1. **FAIL CLOSED.** Missing, unparseable, empty or inconsistent data means stop, flag "needs human review", or refuse.
   Never proceed as if the data were fine.
2. **Test first, one commit per item, never lower the pass count, never weaken a test to make it pass.**
3. **Offline only.** No network in code paths or tests (sockets are blocked in tests); all external data is untrusted.
4. **Private data stays out of git.** `data/`, `contests/`, `incoming/`, `build/`, `mirrors/` are ignored; never open
   `data/patroll.db` for writing in a test or a script (use `Database(path, read_only=True)`).
5. **Legacy identifiers do not change:** `LEGACY_TOKENIZER_ID` and `LEGACY_SOURCE_NAMESPACE`.
6. Do not merge to `main` or push unless asked.

Run the suite with `source .venv/bin/activate && pytest`.
