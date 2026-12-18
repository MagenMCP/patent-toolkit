"""
Security utilities: path traversal prevention, input sanitising, redirect-safe HTTP client, document size limits.

Implements:
- Path traversal prevention
- Input sanitization
- Safe HTTP client configuration
- Document parsing safety
- Prompt injection prevention
"""

from __future__ import annotations

import hashlib
import html
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
from pydantic import HttpUrl, ValidationError

from toolkit.common.config import get_config


class SecurityError(Exception):
    """Security-related error."""
    pass


class PathSecurity:
    """Path traversal prevention and safe file operations."""
    
    def __init__(self, base_path: Optional[Path] = None):
        config = get_config()
        self.base_path = (base_path or config.storage.base_path).resolve()
        self.docs_dir = (self.base_path / config.storage.docs_path).resolve()
        self.exports_dir = (self.base_path / config.storage.exports_path).resolve()
        self.cache_dir = (self.base_path / config.storage.cache_path).resolve()
    
    def resolve_safe(self, user_path: str, subdir: str = "") -> Path:
        """Resolve user-provided path relative to base, preventing traversal."""
        if not user_path or user_path.strip() == "":
            raise SecurityError("Empty path provided")
        
        # Normalize
        user_path = user_path.strip()
        
        # Reject absolute paths
        if Path(user_path).is_absolute():
            raise SecurityError(f"Absolute paths not allowed: {user_path}")
        
        # Reject path traversal attempts
        if ".." in user_path.split("/") or ".." in user_path.split("\\"):
            raise SecurityError(f"Path traversal attempt: {user_path}")
        
        # Construct target path
        if subdir:
            base = getattr(self, f"{subdir}_dir", self.base_path)
        else:
            base = self.base_path
        
        target = (base / user_path).resolve()
        
        # Verify target is within base
        if not target.is_relative_to(base):
            raise SecurityError(f"Path escapes base directory: {user_path}")
        
        return target
    
    def safe_write(self, path: Path, content: bytes, max_size: Optional[int] = None) -> None:
        """Write content with size limit and atomic operation."""
        if max_size and len(content) > max_size:
            raise SecurityError(f"Content exceeds max size: {len(content)} > {max_size}")
        
        # Atomic write via temp file
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False
        ) as tmp:
            tmp.write(content)
            tmp_path = Path(tmp.name)
        
        try:
            tmp_path.replace(path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
    
    def safe_read(self, path: Path, max_size: Optional[int] = None) -> bytes:
        """Read file with size limit."""
        if max_size and path.stat().st_size > max_size:
            raise SecurityError(f"File exceeds max size: {path.stat().st_size} > {max_size}")
        return path.read_bytes()


class InputSanitizer:
    """Sanitize untrusted input for safe processing."""
    
    # HTML entities that could be used for injection
    DANGEROUS_PATTERNS = [
        r"<script\b[^>]*>.*?</script>",
        r"javascript:",
        r"on\w+\s*=",
        r"eval\s*\(",
        r"exec\s*\(",
        r"subprocess",
        r"__import__",
        r"getattr\s*\(",
        r"setattr\s*\(",
    ]
    
    @classmethod
    def sanitize_html(cls, html_text: str, max_length: int = 10_000_000) -> str:
        """Basic HTML sanitization — strip scripts, event handlers."""
        if len(html_text) > max_length:
            raise SecurityError(f"HTML exceeds max length: {len(html_text)}")
        
        # Remove script tags and content
        html_text = re.sub(
            r"<script\b[^>]*>.*?</script>",
            "",
            html_text,
            flags=re.IGNORECASE | re.DOTALL
        )
        
        # Remove event handlers
        html_text = re.sub(
            r"\s+on\w+\s*=\s*[\"'][^\"']*[\"']",
            "",
            html_text,
            flags=re.IGNORECASE
        )
        
        # Remove javascript: URLs
        html_text = re.sub(
            r"href\s*=\s*[\"']javascript:[^\"']*[\"']",
            'href="#"',
            html_text,
            flags=re.IGNORECASE
        )
        
        return html_text
    
    @classmethod
    def sanitize_text(cls, text: str, max_length: int = 1_000_000) -> str:
        """Sanitize plain text for safe logging/display."""
        if len(text) > max_length:
            text = text[:max_length] + "... [truncated]"
        
        # Escape for safe logging
        return html.escape(text)
    
    @classmethod
    def validate_no_code_injection(cls, text: str) -> None:
        """Check for potential code injection patterns."""
        for pattern in cls.DANGEROUS_PATTERNS:
            if re.search(pattern, text, re.IGNORECASE):
                raise SecurityError(f"Potential code injection detected: {pattern}")


from toolkit.common.offline import assert_online  # noqa: E402


MAX_REDIRECTS = 5
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
# Hosts the tool never contacts automatically (the Terms of Use of Unified Patents forbid automated
# collection; see docs/BUSINESS_VERIFICATION.md). The apex and every subdomain are denied, and the
# denylist wins over any allowlist entry.
DENIED_DOMAINS = ("unifiedpatents.com",)


def _normalize_host(host: Optional[str]) -> str:
    return (host or "").strip().lower().rstrip(".")


def host_denied(host: str) -> bool:
    host = _normalize_host(host)
    return any(host == d or host.endswith("." + d) for d in DENIED_DOMAINS)


def host_allowed(host: str, allowed_domains: Optional[list[str]]) -> bool:
    """Allowlist rule. An empty or missing allowlist allows NOTHING.

    - "example.org" matches exactly that host (case-insensitive, a trailing dot is ignored); it does
      NOT match "sub.example.org" or "evilexample.org".
    - "*.example.org" matches any subdomain at any depth, but not "example.org" itself and not
      "evilexample.org"; list the apex separately when both are wanted.
    The denylist (DENIED_DOMAINS) is checked separately and always wins.
    """
    host = _normalize_host(host)
    if not host or not allowed_domains:
        return False
    for entry in allowed_domains:
        entry = _normalize_host(entry)
        if entry.startswith("*."):
            if host.endswith(entry[1:]) and len(host) > len(entry) - 1:
                return True
        elif host == entry:
            return True
    return False


CREDENTIAL_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})


def _origin(url: str) -> tuple[str, str, int]:
    """(scheme, host, port) with the default port filled in."""
    u = httpx.URL(url)
    return (u.scheme, (u.host or "").lower(), u.port or {"http": 80, "https": 443}.get(u.scheme, 0))


def _without_credentials(kwargs: dict) -> dict:
    """Request kwargs without Authorization, Cookie, Proxy-Authorization (any case), `auth` and `cookies`."""
    cleaned = {k: v for k, v in kwargs.items() if k not in ("auth", "cookies")}
    headers = kwargs.get("headers")
    if headers:
        items = headers.items() if hasattr(headers, "items") else headers
        cleaned["headers"] = [(k, v) for k, v in items if str(k).lower() not in CREDENTIAL_HEADERS]
    return cleaned


class SafeHTTPClient:
    """HTTP client with security defaults."""
    
    def __init__(self, allowed_domains: Optional[list[str]] = None, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.allowed_domains = allowed_domains or []
        self._transport = transport  # tests inject httpx.MockTransport; production leaves it None
        self._client: Optional[httpx.AsyncClient] = None
    
    async def __aenter__(self) -> "SafeHTTPClient":
        assert_online("SafeHTTPClient")
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0),
            verify=True,  # Enforce TLS
            follow_redirects=True,
            limits=httpx.Limits(max_connections=5, max_keepalive_connections=2),
            headers={"User-Agent": "PATROLL-Research/0.1"},
            **({"transport": self._transport} if self._transport is not None else {}),
        )
        return self
    
    async def __aexit__(self, *args) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None
    
    async def get(self, url: str, **kwargs) -> httpx.Response:
        """GET with the domain rules applied to the URL and to every redirect hop."""
        return await self._request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs) -> httpx.Response:
        return await self._request("POST", url, **kwargs)

    async def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        """Redirects are never followed by httpx: each hop is checked here before it is requested.

        Refused: a host outside the allowlist (an empty allowlist allows nothing), any
        *.unifiedpatents.com host (its Terms of Use forbid automated access), a downgrade from
        https to http, and more than MAX_REDIRECTS hops.
        """
        assert_online(f"{method} {url}")
        if not self._client:
            raise RuntimeError("Client not initialized. Use async context manager.")
        current = url
        for _hop in range(MAX_REDIRECTS + 1):
            self._check_url(current, previous=url if current != url else None)
            response = await self._client.request(method, current, follow_redirects=False, **kwargs)
            if response.status_code not in REDIRECT_STATUSES or "location" not in response.headers:
                response.raise_for_status()
                return response
            target = str(httpx.URL(current).join(response.headers["location"]))
            if response.status_code in (301, 302, 303) and method != "GET":
                method, kwargs = "GET", {k: v for k, v in kwargs.items() if k not in ("data", "json", "content", "files")}
            if _origin(target) != _origin(current):
                kwargs = _without_credentials(kwargs)  # never send credentials to another origin
            url, current = current, target  # `url` = the page that redirected
        raise SecurityError(f"Too many redirects (more than {MAX_REDIRECTS}) starting at {url}")

    def _check_url(self, url: str, previous: Optional[str] = None) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise SecurityError(f"URL scheme not allowed: {parsed.scheme or '(none)'}")
        if previous and urlparse(previous).scheme == "https" and parsed.scheme != "https":
            raise SecurityError(f"Redirect from https to http refused: {url}")
        host = _normalize_host(parsed.hostname)
        if host_denied(host):
            raise SecurityError(f"Domain not allowed (automated access forbidden): {host}")
        if not host_allowed(host, self.allowed_domains):
            raise SecurityError(f"Domain not allowed: {host or '(none)'}")


class DocumentParserSafety:
    """Safe document parsing with size limits and no code execution."""
    
    MAX_PDF_SIZE = 50 * 1024 * 1024  # 50 MB
    MAX_HTML_SIZE = 10 * 1024 * 1024  # 10 MB
    MAX_TEXT_SIZE = 5 * 1024 * 1024   # 5 MB
    
    @classmethod
    def validate_pdf(cls, path: Path) -> None:
        """Validate PDF before parsing."""
        if not path.exists():
            raise SecurityError(f"File not found: {path}")
        
        size = path.stat().st_size
        if size > cls.MAX_PDF_SIZE:
            raise SecurityError(f"PDF too large: {size} bytes > {cls.MAX_PDF_SIZE}")
        
        # Check magic bytes
        with open(path, "rb") as f:
            header = f.read(4)
            if header != b"%PDF":
                raise SecurityError("Invalid PDF header")
    
    @classmethod
    def validate_html(cls, path: Path) -> None:
        """Validate HTML before parsing."""
        if not path.exists():
            raise SecurityError(f"File not found: {path}")
        
        size = path.stat().st_size
        if size > cls.MAX_HTML_SIZE:
            raise SecurityError(f"HTML too large: {size} bytes > {cls.MAX_HTML_SIZE}")
    
    @classmethod
    def extract_text_pdfminer(cls, path: Path) -> str:
        """Extract text using pdfminer (pure Python, no native code)."""
        return cls.extract_pdf_text_and_pages(path)[0]

    @classmethod
    def extract_pdf_text_and_pages(cls, path: Path) -> tuple[str, list[tuple[int, int, int]]]:
        """Text of a PDF, extracted page by page, and the page map: (page number, char_start, char_end) ranges
        that tile the text. Text cut at MAX_TEXT_SIZE ends with a marker that belongs to no page."""
        cls.validate_pdf(path)
        
        # Import inside function to avoid hard dependency at module level
        try:
            from pdfminer.high_level import extract_text
            from pdfminer.layout import LAParams
        except ImportError:
            raise SecurityError("pdfminer.six not installed")
        
        laparams = LAParams(
            all_texts=True,
            detect_vertical=True,
            word_margin=0.1,
            char_margin=2.0,
            line_margin=0.5,
            boxes_flow=0.5,
        )
        
        from pdfminer.pdfpage import PDFPage
        with open(path, "rb") as f:
            page_count = sum(1 for _ in PDFPage.get_pages(f))
        parts: list[str] = []
        pages: list[tuple[int, int, int]] = []
        total = 0
        for index in range(page_count):
            page_text = extract_text(str(path), laparams=laparams, page_numbers=[index])
            room = cls.MAX_TEXT_SIZE - total
            truncated = len(page_text) > room
            page_text = page_text[:max(room, 0)]
            pages.append((index + 1, total, total + len(page_text)))
            parts.append(page_text)
            total += len(page_text)
            if truncated:
                parts.append("\n... [truncated]")
                break
        return "".join(parts), pages
    
    @classmethod
    def extract_text_html(cls, path: Path) -> str:
        """Extract text from HTML using BeautifulSoup."""
        cls.validate_html(path)
        
        from bs4 import BeautifulSoup
        
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        
        soup = BeautifulSoup(content, "lxml")
        
        # Remove script and style elements
        for elem in soup(["script", "style", "noscript"]):
            elem.decompose()
        
        text = soup.get_text(separator="\n", strip=True)
        
        if len(text) > cls.MAX_TEXT_SIZE:
            text = text[:cls.MAX_TEXT_SIZE] + "\n... [truncated]"
        
        return text


class PromptInjectionPrevention:
    """Sanitize free text before it goes into a prompt. Quotations (VerbatimQuote) are data and pass unchanged."""

    @classmethod
    def sanitize_for_llm(cls, text: str, max_tokens: int = 8000) -> str:
        """Sanitize free text for safe LLM consumption.

        A VerbatimQuote (an evidence quotation) is returned unchanged: quotes are data,
        passed in structured fields, and are never truncated or rewritten (S5).
        """
        from toolkit.quoteverify.quotes import VerbatimQuote
        if isinstance(text, VerbatimQuote):
            return text
        # Truncate
        words = text.split()
        if len(words) > max_tokens * 0.75:  # Rough token estimate
            text = " ".join(words[:int(max_tokens * 0.75)]) + " ... [truncated]"
        
        # Remove potential injection patterns
        text = re.sub(r"ignore\s+previous\s+instructions", "", text, flags=re.IGNORECASE)
        text = re.sub(r"system\s*:", "", text, flags=re.IGNORECASE)
        text = re.sub(r"assistant\s*:", "", text, flags=re.IGNORECASE)
        text = re.sub(r"user\s*:", "", text, flags=re.IGNORECASE)
        
        return text


def compute_content_hash(content: bytes) -> str:
    """Compute SHA256 hash of content."""
    return hashlib.sha256(content).hexdigest()


def validate_url(url: str, allowed_domains: Optional[list[str]] = None) -> HttpUrl:
    """Validate and parse a URL against the allowlist (empty = nothing allowed) and the denylist."""
    parsed = HttpUrl(url)
    if host_denied(parsed.host or ""):
        raise SecurityError(f"Domain not allowed (automated access forbidden): {parsed.host}")
    if not host_allowed(parsed.host or "", allowed_domains):
        raise SecurityError(f"Domain not allowed: {parsed.host}")
    return parsed
