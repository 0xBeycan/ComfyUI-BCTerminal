"""The security rules, ComfyUI-free: when the pack is on, its password, the login and its slowdown, the session
tokens, and the Host / Origin / Sec-Fetch-Site checks every request passes before anything else.
"""
import asyncio
import hashlib
import hmac
import ipaddress
import os
import secrets
import time
import urllib.parse
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping

PASSWORD_FILE = "password"
TOKEN_LIMIT = 64  # logged-in browsers kept; the oldest is dropped beyond this
FAILURE_DELAY_BASE = 0.5  # seconds before the answer to the first wrong password
FAILURE_DELAY_CAP = 30.0  # the most a wrong-password delay grows to
CLIENT_LIMIT = 1024  # client addresses whose failures are remembered


# --- When the pack is on ---------------------------------------------------------------------------------------

def is_loopback(host: str) -> bool:
    """A loopback address or the name localhost (bracketed IPv6 accepted). No DNS lookup: a name could resolve
    differently later (DNS rebinding)."""
    host = host.strip().lower().strip("[]")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def listen_addresses(listen: str) -> tuple[str, ...]:
    """ComfyUI's --listen value as its addresses (a comma-separated list)."""
    return tuple(a.strip().lower() for a in listen.split(",") if a.strip())


def off_reason(addresses: Iterable[str], allow_remote: bool) -> str | None:
    """Why the pack is off, or None when it is on: on when every listen address is loopback, or under the
    opt-in."""
    addresses = list(addresses)
    if allow_remote:
        return None
    if not addresses:
        return "ComfyUI's listen address is unknown: start it with --listen 127.0.0.1"
    remote = [a for a in addresses if not is_loopback(a)]
    if remote:
        return (f"ComfyUI listens on {', '.join(remote)}, which other machines can reach. The terminal is on only "
                "when ComfyUI listens on loopback addresses (--listen 127.0.0.1), or with BCTERMINAL_ALLOW_REMOTE=1 "
                "set before ComfyUI starts (see the README's Security section first)")
    return None


# --- The password ----------------------------------------------------------------------------------------------

def _inside(folder: str, path: str) -> str:
    """path resolved, links followed; raises unless it stays inside folder."""
    folder = os.path.realpath(folder)
    resolved = os.path.realpath(path)
    if os.path.commonpath([folder, resolved]) != folder:
        raise PermissionError(f"{path} leads outside {folder}")
    return resolved


def generated_password(folder: str) -> tuple[str, str]:
    """The password kept in folder/password (0600, the process owner's only), made at the first start.
    Returns (password, path). The password is never logged; the caller logs the path."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = _inside(folder, os.path.join(folder, PASSWORD_FILE))
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        with open(path, encoding="utf-8") as file:
            password = file.read().strip()
        if len(password) < 12:
            raise ValueError(f"{path} holds no usable password: delete it and restart ComfyUI to make a new one")
        return password, path
    password = secrets.token_urlsafe(18)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(password + "\n")
    return password, path


# --- Login and session tokens ----------------------------------------------------------------------------------

def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


class Auth:
    """The password check and the tokens of logged-in browsers, held in memory: a restart asks again."""

    def __init__(self, password: str, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self._password = _digest(password)
        self._tokens: OrderedDict[bytes, None] = OrderedDict()  # sha256 of each token
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._failures: OrderedDict[str, int] = OrderedDict()  # per client address
        self._total_failures = 0

    def delay(self, client: str) -> float:
        """Seconds a login from client waits before its password is checked: doubling with each failure, from
        that address or from any (behind a proxy every client has the proxy's address), up to the cap."""
        failures = max(self._failures.get(client, 0), self._total_failures)
        if failures == 0:
            return 0.0
        return min(FAILURE_DELAY_BASE * 2 ** (failures - 1), FAILURE_DELAY_CAP)

    async def login(self, client: str, password: object) -> str | None:
        """Checks a password, one attempt at a time; returns a new session token, or None."""
        async with self._lock:
            wait = self.delay(client)
            if wait:
                await self._sleep(wait)
            given = password if isinstance(password, str) else ""
            if hmac.compare_digest(_digest(given), self._password):
                self._failures.pop(client, None)
                self._total_failures = 0
                return self._issue()
            self._failures[client] = self._failures.pop(client, 0) + 1
            while len(self._failures) > CLIENT_LIMIT:
                self._failures.popitem(last=False)
            self._total_failures += 1
            return None

    def _issue(self) -> str:
        token = secrets.token_urlsafe(32)
        self._tokens[_digest(token)] = None
        while len(self._tokens) > TOKEN_LIMIT:
            self._tokens.popitem(last=False)
        return token

    def valid(self, token: str | None) -> bool:
        """Whether token is a live session token; compared in constant time against every one."""
        if not token:
            return False
        digest = _digest(token)
        found = False
        for known in self._tokens:
            found |= hmac.compare_digest(digest, known)
        return found

    def logout(self, token: str | None) -> None:
        if token:
            self._tokens.pop(_digest(token), None)


# --- Host, Origin, Sec-Fetch-Site ------------------------------------------------------------------------------

def _hostname(host: str) -> str:
    """The name or address of a Host header value, without its port, lower case."""
    parsed = urllib.parse.urlsplit("//" + host.strip())
    try:
        return (parsed.hostname or "").lower()
    except ValueError:
        return ""


def check_headers(method: str, headers: Mapping[str, str], addresses: Iterable[str], allow_remote: bool,
                  allowed_hosts: Iterable[str], websocket: bool = False) -> str | None:
    """Why a request is refused, or None. ComfyUI's own origin check is not relied on: it acts only on a loopback
    Host and --enable-cors-header replaces it.
      - Host: a loopback name or address, or one of ComfyUI's listen addresses; under the opt-in also a name in
        BCTERMINAL_ALLOWED_HOSTS. A page on another name pointing at this machine (DNS rebinding) is refused.
      - Origin, when sent, names the same host and port as Host. A WebSocket upgrade, a POST or a DELETE
        without one is refused: browsers always send it there.
      - Sec-Fetch-Site, when sent, is same-origin."""
    host = headers.get("Host", "")
    name = _hostname(host)
    if not name:
        return "the request has no Host header"
    allowed = {a for a in addresses if a not in ("0.0.0.0", "::")}
    if allow_remote:
        allowed |= set(allowed_hosts)
    if not (is_loopback(name) or name in allowed):
        return (f"the host {name} is not one the terminal answers on: open ComfyUI at a loopback address, or add "
                "the name to BCTERMINAL_ALLOWED_HOSTS (with BCTERMINAL_ALLOW_REMOTE=1)")
    origin = headers.get("Origin")
    if origin is None:
        if websocket or method.upper() not in ("GET", "HEAD"):
            return "the request has no Origin header"
    else:
        parsed = urllib.parse.urlsplit(origin)
        if parsed.scheme not in ("http", "https") or parsed.netloc.lower() != host.strip().lower():
            return "the request comes from another site (its Origin does not match the Host)"
    fetch_site = headers.get("Sec-Fetch-Site")
    if fetch_site is not None and fetch_site != "same-origin":
        return "the request comes from another site (Sec-Fetch-Site)"
    return None
