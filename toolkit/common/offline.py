"""Network kill switch (S2).

Offline mode is ON by default (``offline: true`` in the packaged defaults). While it is on,
every outbound HTTP or socket attempt raises OfflineModeError:

* ``assert_online()`` is called by SafeHTTPClient before it opens or uses a client.
* ``install_network_guard()`` wraps httpx's ``send`` and the socket entry points
  (connect, connect_ex, sendto, sendmsg, create_connection, getaddrinfo, gethostbyname) as a backstop for
  code that bypasses SafeHTTPClient. Each wrapper re-reads the switch on every call.
  Unix-domain sockets (local IPC) are not network access and stay allowed.

To go online: ``PATROLL_OFFLINE=0`` or ``offline: false`` in ./config/user.yaml.
"""

from __future__ import annotations

import socket
from typing import Any

import httpx


class OfflineModeError(RuntimeError):
    """A network operation was attempted while offline mode is on."""


def is_offline() -> bool:
    from toolkit.common.config import get_config
    try:
        return get_config().offline
    except Exception:  # an unreadable configuration must not open the network
        return True


def assert_online(what: str = "network access") -> None:
    if is_offline():
        raise OfflineModeError(
            f"offline mode is on: refusing {what}. Set PATROLL_OFFLINE=0 to allow network access.")


_originals: dict[str, Any] = {}


def _wrap(name: str, original: Any, describe) -> Any:
    def guarded(*args: Any, **kwargs: Any) -> Any:
        if is_offline() and not _is_unix_socket(args):
            raise OfflineModeError(
                f"offline mode is on: refusing {name}{describe(args)}. "
                "Set PATROLL_OFFLINE=0 to allow network access.")
        return original(*args, **kwargs)
    guarded.__wrapped__ = original  # type: ignore[attr-defined]
    guarded.__patroll_guard__ = True  # type: ignore[attr-defined]
    return guarded


def _is_unix_socket(args: tuple) -> bool:
    return bool(args) and isinstance(args[0], socket.socket) and \
        args[0].family == getattr(socket, "AF_UNIX", None)


def install_network_guard() -> None:
    """Idempotently wrap the network entry points. Safe to call many times."""
    if _originals:
        return
    targets = [
        (socket.socket, "connect"), (socket.socket, "connect_ex"),
        (socket.socket, "sendto"), (socket.socket, "sendmsg"),  # UDP needs no connect()
        (socket, "create_connection"), (socket, "getaddrinfo"), (socket, "gethostbyname"),
        (httpx.Client, "send"), (httpx.AsyncClient, "send"),
    ]
    for owner, attr in targets:
        original = getattr(owner, attr)
        _originals[f"{id(owner)}:{attr}"] = (owner, attr, original)
        label = f"{getattr(owner, '__name__', owner)}.{attr}"
        if attr == "send" and owner is httpx.AsyncClient:
            async def guarded_async(self: Any, request: Any, *a: Any, _orig: Any = original, **kw: Any) -> Any:
                assert_online(f"{request.method} {request.url}")
                return await _orig(self, request, *a, **kw)
            setattr(owner, attr, guarded_async)
        elif attr == "send":
            def guarded_sync(self: Any, request: Any, *a: Any, _orig: Any = original, **kw: Any) -> Any:
                assert_online(f"{request.method} {request.url}")
                return _orig(self, request, *a, **kw)
            setattr(owner, attr, guarded_sync)
        else:
            setattr(owner, attr, _wrap(label, original, lambda a: f"({a[1:2] or a[:1]!r})"))


def guard_active() -> bool:
    return bool(_originals)


def require_guard() -> None:
    """Refuse to continue while offline unless the network guard is installed in this process."""
    if is_offline() and not guard_active():
        raise OfflineModeError(
            "offline mode is on but the network guard is not active in this process: refusing to start. "
            "Call install_network_guard() first, or set PATROLL_OFFLINE=0 to allow network access.")


def child_environment(base: "dict[str, str] | None" = None) -> "dict[str, str]":
    """Environment for a subprocess the CLI starts: it inherits the effective offline switch.

    PATROLL_OFFLINE carries the parent's effective state (so a config-file setting also reaches the
    child); PATROLL_GUARD_REQUIRED=1 tells the child it must install the guard before doing anything.
    """
    import os
    env = dict(os.environ if base is None else base)
    offline = is_offline()
    env["PATROLL_OFFLINE"] = "1" if offline else "0"
    if offline:
        env["PATROLL_GUARD_REQUIRED"] = "1"
    else:
        env.pop("PATROLL_GUARD_REQUIRED", None)
    return env


def remove_network_guard() -> None:
    """Undo install_network_guard (used by tests)."""
    for owner, attr, original in _originals.values():
        setattr(owner, attr, original)
    _originals.clear()
