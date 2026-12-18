# Limitations

- Patent PDFs: column and line numbers come from OCR positions. A line number is interpolated from the margin numbers
  (5, 10, ...) of its page and trusted only with at least `LocateRules.min_margin_numbers` of them; otherwise the line
  is unknown and the location map says so. Thresholds in `LocateRules` are starting values, not validated on real scans.
- Application paragraph maps need at least `min_paragraph_coverage` of the numbers 1..max in order; OCR variants of the
  marker (`0.054`, `0054.`, `0044)`) are only partly handled.
- OCR-tolerant matching ignores case, spacing, hyphens, quote styles, (R)/(TM) symbols and stray margin numbers. It does
  not tolerate changed or dropped words; a match from this tier is always labelled.
- The library is single-user SQLite, not thread-safe, one connection per `Database` object. Only RFC mirrors are supported.
- There is no command line in this repository: operations are Python functions (`import_rfc_mirror`, `reindex_library`,
  `attach_library_pdf`, `LibrarySearcher.search`).
- The schema keeps the table `contest_documents` (and, in older files, the tables of the retired contest pipeline) for
  compatibility with existing database files.
