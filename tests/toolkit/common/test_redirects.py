"""SafeHTTPClient redirects, domain allow/deny, credential stripping. Moved from test_codex_review3_batch3.py and test_codex_review4_batch_b.py."""

from __future__ import annotations

import pytest


class TestNo9_SafeHttpClientRedirectsAndDomains:
    """No network: httpx.MockTransport records what would be sent."""

    @pytest.fixture(autouse=True)
    def online(self, monkeypatch):
        from toolkit.common import security
        monkeypatch.setattr(security, "assert_online", lambda *a, **k: None)

    def run(self, allowed, url, routes, method="get"):
        import asyncio
        import httpx
        from toolkit.common.security import SafeHTTPClient
        sent = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(str(request.url))
            target = routes.get(str(request.url))
            if target is None:
                return httpx.Response(200, text="ok")
            return httpx.Response(302, headers={"location": target})

        async def go():
            async with SafeHTTPClient(allowed, transport=httpx.MockTransport(handler)) as c:
                return await getattr(c, method)(url)
        try:
            return asyncio.run(go()), sent
        except Exception as e:  # noqa: BLE001
            return e, sent

    def test_a_redirect_to_a_disallowed_host_is_never_followed(self):
        from toolkit.common.security import SecurityError
        result, sent = self.run(["good.example"], "https://good.example/a",
                                {"https://good.example/a": "https://evil.example/steal"})
        assert isinstance(result, SecurityError) and "evil.example" in str(result)
        assert sent == ["https://good.example/a"]  # the second hop was never requested

    def test_every_hop_is_checked_not_just_the_first(self):
        from toolkit.common.security import SecurityError
        result, sent = self.run(["good.example"], "https://good.example/a", {
            "https://good.example/a": "https://good.example/b",
            "https://good.example/b": "https://evil.example/c"})
        assert isinstance(result, SecurityError)
        assert sent == ["https://good.example/a", "https://good.example/b"]

    def test_allowed_redirects_are_followed(self):
        result, sent = self.run(["good.example"], "https://good.example/a",
                                {"https://good.example/a": "https://good.example/b"})
        assert result.status_code == 200 and sent == ["https://good.example/a", "https://good.example/b"]

    def test_relative_redirects_resolve_against_the_current_url(self):
        result, sent = self.run(["good.example"], "https://good.example/a", {"https://good.example/a": "/b"})
        assert result.status_code == 200 and sent[-1] == "https://good.example/b"

    def test_a_downgrade_to_plain_http_is_refused(self):
        from toolkit.common.security import SecurityError
        result, sent = self.run(["good.example"], "https://good.example/a",
                                {"https://good.example/a": "http://good.example/b"})
        assert isinstance(result, SecurityError) and sent == ["https://good.example/a"]

    def test_redirect_loops_stop(self):
        from toolkit.common.security import SecurityError
        result, _ = self.run(["good.example"], "https://good.example/a", {
            "https://good.example/a": "https://good.example/b", "https://good.example/b": "https://good.example/a"})
        assert isinstance(result, SecurityError) and "redirect" in str(result).lower()

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_an_empty_allowlist_denies_everything(self, method):
        from toolkit.common.security import SecurityError
        for allowed in ([], None):
            result, sent = self.run(allowed, "https://good.example/a", {}, method)
            assert isinstance(result, SecurityError) and sent == []

    @pytest.mark.parametrize("url", [
        "https://unifiedpatents.com/", "https://patroll.unifiedpatents.com/contest/1",
        "https://portal.unifiedpatents.com/x", "https://a.b.UnifiedPatents.com./y"])
    def test_unifiedpatents_is_denied_even_if_someone_allowlists_it(self, url):
        from toolkit.common.security import SecurityError
        host = url.split("/")[2].rstrip(".").lower()
        result, sent = self.run([host, "unifiedpatents.com", "*.unifiedpatents.com"], url, {})
        assert isinstance(result, SecurityError) and "unifiedpatents" in str(result).lower() and sent == []

    def test_a_redirect_into_unifiedpatents_is_refused(self):
        from toolkit.common.security import SecurityError
        result, sent = self.run(["good.example", "*.unifiedpatents.com"], "https://good.example/a",
                                {"https://good.example/a": "https://portal.unifiedpatents.com/x"})
        assert isinstance(result, SecurityError) and sent == ["https://good.example/a"]

    @pytest.mark.parametrize("allowed, host, ok", [
        (["example.org"], "example.org", True),
        (["example.org"], "EXAMPLE.org", True),
        (["example.org"], "example.org.", True),
        (["example.org"], "sub.example.org", False),       # exact entries never match subdomains
        (["example.org"], "evilexample.org", False),
        (["example.org"], "example.org.evil.com", False),
        (["*.example.org"], "sub.example.org", True),      # a wildcard matches subdomains at any depth
        (["*.example.org"], "a.b.example.org", True),
        (["*.example.org"], "example.org", False),         # ...but not the apex
        (["*.example.org"], "evilexample.org", False),
        ([], "example.org", False),
    ])
    def test_subdomain_matching_rule(self, allowed, host, ok):
        from toolkit.common.security import host_allowed
        assert host_allowed(host, allowed) is ok

    def test_userinfo_tricks_use_the_real_host(self):
        from toolkit.common.security import SecurityError
        result, sent = self.run(["good.example"], "https://good.example@evil.example/a", {})
        assert isinstance(result, SecurityError) and sent == []

    def test_validate_url_with_an_empty_allowlist_denies(self):
        from toolkit.common.security import SecurityError, validate_url
        with pytest.raises(SecurityError):
            validate_url("https://good.example/", [])
        assert validate_url("https://good.example/", ["good.example"])


class TestNo8_RedirectsStripCredentialsAcrossOrigins:
    @pytest.fixture(autouse=True)
    def online(self, monkeypatch):
        """Online for these tests (conftest restores the guard and the offline switch afterwards)."""
        from toolkit.common.config import get_config
        monkeypatch.setenv("PATROLL_OFFLINE", "0")
        get_config.cache_clear()

    def run(self, allowed, url, routes, headers):
        import asyncio
        import httpx
        from toolkit.common.security import SafeHTTPClient
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((str(request.url), {k.lower(): v for k, v in request.headers.items()}))
            target = routes.get(str(request.url))
            return httpx.Response(302, headers={"location": target}) if target else httpx.Response(200, text="ok")

        async def go():
            async with SafeHTTPClient(allowed, transport=httpx.MockTransport(handler)) as c:
                return await c.get(url, headers=headers)
        asyncio.run(go())
        return seen

    SECRETS = {"Authorization": "Bearer s3cret", "Cookie": "sid=1", "Proxy-Authorization": "Basic abc",
               "Accept": "text/plain"}

    @pytest.mark.parametrize("target", ["https://other.example/b", "https://good.example:8443/b"])
    def test_origin_change_drops_the_credentials(self, target):
        seen = self.run(["good.example", "other.example"], "https://good.example/a",
                        {"https://good.example/a": target}, dict(self.SECRETS))
        (_, first), (_, second) = seen
        assert first["authorization"] == "Bearer s3cret" and first["cookie"] == "sid=1"
        for name in ("authorization", "cookie", "proxy-authorization"):
            assert name not in second, name
        assert second["accept"] == "text/plain"  # other headers survive

    def test_same_origin_keeps_them(self):
        seen = self.run(["good.example"], "https://good.example/a",
                        {"https://good.example/a": "/b"}, dict(self.SECRETS))
        assert seen[1][1]["authorization"] == "Bearer s3cret" and seen[1][1]["cookie"] == "sid=1"

    def test_lower_case_header_names_are_stripped_too(self):
        seen = self.run(["good.example", "other.example"], "https://good.example/a",
                        {"https://good.example/a": "https://other.example/b"}, {"authorization": "Bearer x"})
        assert "authorization" not in seen[1][1]
