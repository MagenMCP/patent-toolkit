# SECURITY.md

The toolkit reads files and documents that come from outside (RFC mirrors, PDFs, HTML). All of that is untrusted data.

## Threats and mitigations

| Threat | Mitigation |
|---|---|
| Path traversal in file names or labels | `PathSecurity.resolve_safe`: relative paths only, no `..`, result must be inside the configured base (`Path.resolve().is_relative_to(base)`); `store_record` accepts only `[A-Za-z0-9_-]{1,32}` labels |
| Hostile PDF or HTML | Size limits before parsing (`DocumentParserSafety`), text extraction only (pdfminer, BeautifulSoup), no code execution, parsing wrapped so a bad file is a refusal, not a crash |
| XML external entities | `defusedxml` for every XML input (the RFC index) |
| SQL injection | Parameterized queries only; table names in SQL are constants, never input |
| Unwanted network access | Offline by default: `toolkit.common.offline` guards httpx and the socket entry points; `PATROLL_OFFLINE=0` is required to go online. `SafeHTTPClient` additionally enforces a domain allowlist (empty allowlist denies everything), re-checks every redirect hop, refuses an https-to-http downgrade, and strips credentials when a redirect changes origin |
| Prompt or Markdown injection from document text | `toolkit.safemd` renders untrusted text inert; `PromptInjectionPrevention.sanitize_for_llm` never alters a `VerbatimQuote` |
| Tampered or stale derived data | Page maps and quote checks are fingerprinted with the SHA-256 of the text they were built from; a mismatch invalidates them |
| Secrets | `.env` and key files are git-ignored; no secrets in code or logs |
| Private data in git | `data/`, `contests/`, `incoming/`, `build/` and `mirrors/` are git-ignored and a test fails if anything under them is tracked |

`unifiedpatents.com` and its subdomains are denied by `SafeHTTPClient` and `validate_url` even if someone allow-lists them
(their terms forbid automated collection).

## Rules

1. External data is validated before use; unknown or malformed input is refused (FAIL CLOSED, see docs/ENGINEERING_RULES.md).
2. No `eval`, `exec` or `subprocess` with `shell=True` on external data.
3. TLS verification stays on for every HTTP request.
4. Tests use synthetic fixtures and never open a network connection (the test suite blocks sockets).

Report a vulnerability by opening a private issue with a minimal reproducer.
