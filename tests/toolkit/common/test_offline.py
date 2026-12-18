"""Offline guard. Moved from tests/unit/test_offline_mode.py (the CLI test is dropped) and test_codex_review3_batch3.py."""

from __future__ import annotations

import asyncio
import socket

import httpx
import pytest

from toolkit.common import offline
from toolkit.common.config import Config, get_config
from toolkit.common.offline import OfflineModeError, assert_online, is_offline
from toolkit.common.security import SafeHTTPClient


@pytest.fixture
def guarded():
    offline.install_network_guard()
    yield
    offline.remove_network_guard()


def test_offline_is_on_by_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PATROLL_OFFLINE", raising=False)
    assert Config().offline is True


@pytest.mark.parametrize("value,expected", [("0", False), ("false", False), ("1", True), ("true", True)])
def test_env_var_controls_the_switch(tmp_path, monkeypatch, value, expected):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATROLL_OFFLINE", value)
    assert Config().offline is expected


def test_assert_online_raises_when_offline(guarded):
    assert is_offline()
    with pytest.raises(OfflineModeError):
        assert_online("anything")


def test_sync_httpx_client_is_blocked(guarded):
    with pytest.raises(OfflineModeError):
        httpx.get("https://example.org/")


def test_async_httpx_client_is_blocked(guarded):
    async def go():
        async with httpx.AsyncClient() as c:
            await c.get("https://example.org/")
    with pytest.raises(OfflineModeError):
        asyncio.run(go())


def test_safe_http_client_is_blocked_before_opening(guarded):
    async def go():
        async with SafeHTTPClient(["example.org"]) as c:
            await c.get("https://example.org/")
    with pytest.raises(OfflineModeError):
        asyncio.run(go())


@pytest.mark.parametrize("call", [
    lambda: socket.create_connection(("example.org", 443)),
    lambda: socket.getaddrinfo("example.org", 443),
    lambda: socket.gethostbyname("example.org"),
    lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("93.184.216.34", 80)),
    lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect_ex(("93.184.216.34", 80)),
], ids=["create_connection", "getaddrinfo", "gethostbyname", "connect", "connect_ex"])
def test_raw_socket_attempts_are_blocked(guarded, call):
    with pytest.raises(OfflineModeError):
        call()


def test_unix_sockets_are_not_network_access(guarded, tmp_path):
    a, b = socket.socketpair()
    a.close(); b.close()  # local IPC is untouched by the guard (no OfflineModeError)


def test_switching_offline_off_removes_the_block(guarded, monkeypatch, tmp_path):
    monkeypatch.setenv("PATROLL_OFFLINE", "0")
    get_config.cache_clear()
    assert not is_offline()
    assert_online("allowed now")
    with pytest.raises(Exception) as err:  # the test-suite socket guard still stops real traffic
        socket.getaddrinfo("example.org", 80)
    assert not isinstance(err.value, OfflineModeError)


def test_unreadable_config_fails_closed(guarded, monkeypatch):
    monkeypatch.setattr(Config, "offline", property(lambda self: 1 / 0))
    assert is_offline()


class TestNo8_OfflineGuardUdpAndSubprocesses:
    @pytest.fixture
    def guarded(self):
        from toolkit.common import offline
        offline.install_network_guard()
        yield
        offline.remove_network_guard()

    @pytest.mark.parametrize("send", [
        lambda s: s.sendto(b"x", ("93.184.216.34", 53)),
        lambda s: s.sendmsg([b"x"], [], 0, ("93.184.216.34", 53)),
    ], ids=["sendto", "sendmsg"])
    def test_udp_sends_are_blocked_while_offline(self, guarded, send):
        import socket
        from toolkit.common.offline import OfflineModeError
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            with pytest.raises(OfflineModeError):
                send(s)
        finally:
            s.close()

    def test_unix_sockets_stay_usable(self, guarded):
        import socket
        a, b = socket.socketpair()
        try:
            a.sendmsg([b"ping"])
            assert b.recv(10) == b"ping"
        finally:
            a.close(); b.close()

    def test_a_subprocess_started_with_the_child_environment_is_offline_and_guarded(self, tmp_path):
        import os
        import subprocess
        import sys
        from pathlib import Path
        from toolkit.common.offline import child_environment
        src = str(Path(__file__).resolve().parents[3])
        env = child_environment({**os.environ, "PYTHONPATH": src})
        code = ("import socket\n"
                "from toolkit.common.offline import install_network_guard, is_offline, guard_active, OfflineModeError\n"
                "install_network_guard()\n"
                "assert is_offline() and guard_active()\n"
                "s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
                "try:\n    s.sendto(b'x', ('93.184.216.34', 53))\n"
                "except OfflineModeError:\n    print('BLOCKED')\n")
        out = subprocess.run([sys.executable, "-c", code], env=env, cwd=tmp_path, capture_output=True, text=True)
        assert out.stdout.strip() == "BLOCKED", out.stderr

    def test_child_environment_passes_the_effective_offline_state(self, monkeypatch):
        from toolkit.common.config import get_config
        from toolkit.common.offline import child_environment
        monkeypatch.setenv("PATROLL_OFFLINE", "1")
        get_config.cache_clear()
        env = child_environment({"PATH": "/bin"})
        assert env["PATROLL_OFFLINE"] == "1" and env["PATROLL_GUARD_REQUIRED"] == "1" and env["PATH"] == "/bin"
        monkeypatch.setenv("PATROLL_OFFLINE", "0")
        get_config.cache_clear()
        env = child_environment({})
        assert env["PATROLL_OFFLINE"] == "0" and "PATROLL_GUARD_REQUIRED" not in env

    def test_require_guard_refuses_while_offline_without_an_installed_guard(self, monkeypatch):
        from toolkit.common import offline
        from toolkit.common.config import get_config
        monkeypatch.setenv("PATROLL_OFFLINE", "1")
        get_config.cache_clear()
        offline.remove_network_guard()
        assert offline.is_offline() and not offline.guard_active()
        with pytest.raises(offline.OfflineModeError, match="guard"):
            offline.require_guard()
        offline.install_network_guard()
        try:
            offline.require_guard()  # fine once the guard is active
        finally:
            offline.remove_network_guard()
