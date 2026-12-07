"""The security rules, ComfyUI-free: when the pack is on, its password, the login and its slowdown, the session
tokens, and the Host / Origin / Sec-Fetch-Site checks every request passes before anything else.
"""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import time
import urllib.parse
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping

PASSWORD_FILE = "password"
LOGINS_FILE = "logins.json"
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


def private_file(folder: str, name: str) -> str:
    """The path of name in folder (made 0700 if missing), checked to stay inside it, links followed."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return _inside(folder, os.path.join(folder, name))


def generated_password(folder: str) -> tuple[str, str]:
    """The password kept in folder/password (0600, the process owner's only), made at the first start.
    Returns (password, path). The password is never logged; the caller logs the path."""
    path = private_file(folder, PASSWORD_FILE)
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
    """The password check and the tokens of logged-in browsers.

    A token is kept only as sha256(password, token): the logins file (0600, next to the password file) lets no one
    log in, and a new password ends every login. With a logins file a login outlives ComfyUI's restarts until its
    lifetime ends; without one (lifetime 0) it lasts until ComfyUI stops."""

    def __init__(self, password: str, logins: str | None = None, lifetime: float = 0.0,
                 now: Callable[[], float] = time.time, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self._secret = password
        self._password = _digest(password)
        self._logins = logins if lifetime > 0 else None
        self.lifetime = lifetime
        self._tokens: OrderedDict[bytes, float] = OrderedDict()  # digest -> expiry (epoch seconds, inf: none)
        self._now = now
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._failures: OrderedDict[str, int] = OrderedDict()  # per client address
        self._total_failures = 0
        self._load()

    def _token_digest(self, token: str) -> bytes:
        return _digest(self._secret + "\0" + token)

    def _load(self) -> None:
        """The logins of earlier runs that have not expired; an unreadable file is treated as empty."""
        if self._logins is None or not os.path.exists(self._logins):
            return
        try:
            with open(self._logins, encoding="utf-8") as file:
                entries = json.load(file).get("logins", [])
            now = self._now()
            for digest, expiry in entries:
                if isinstance(expiry, (int, float)) and expiry > now:
                    self._tokens[bytes.fromhex(digest)] = float(expiry)
        except (OSError, ValueError, TypeError, AttributeError):
            self._tokens.clear()
        while len(self._tokens) > TOKEN_LIMIT:
            self._tokens.popitem(last=False)

    def _save(self) -> None:
        """Writes the logins file whole (a new file, 0600, moved over the old one)."""
        if self._logins is None:
            return
        temporary = f"{self._logins}.{secrets.token_hex(4)}.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump({"logins": [[d.hex(), e] for d, e in self._tokens.items()]}, file)
        os.replace(temporary, self._logins)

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
        now = self._now()
        for digest in [d for d, e in self._tokens.items() if e <= now]:
            del self._tokens[digest]
        self._tokens[self._token_digest(token)] = now + self.lifetime if self.lifetime > 0 else float("inf")
        while len(self._tokens) > TOKEN_LIMIT:
            self._tokens.popitem(last=False)
        self._save()
        return token

    def valid(self, token: str | None) -> bool:
        """Whether token is a live session token; compared in constant time against every one."""
        if not token:
            return False
        digest = self._token_digest(token)
        now = self._now()
        found = False
        for known, expiry in self._tokens.items():
            found |= hmac.compare_digest(digest, known) and expiry > now
        return found

    def logout(self, token: str | None) -> None:
        if token and self._tokens.pop(self._token_digest(token), None) is not None:
            self._save()


# --- Local use ------------------------------------------------------------------------------------------------

# Headers a reverse proxy or tunnel adds: their presence means the request did not come from this machine's own
# browser, even when the proxy reached ComfyUI on a loopback address.
FORWARDING_HEADERS = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Real-IP",
                      "CF-Connecting-IP", "True-Client-IP", "X-Original-Forwarded-For")


def local_problem(remote: str | None, headers: Mapping[str, str]) -> str | None:
    """Why a request without a password is refused, or None: it must come from this machine (a loopback peer)
    and not through a proxy or tunnel that forwards other machines' requests."""
    proxied = [h for h in FORWARDING_HEADERS if h in headers]
    if proxied or not remote or not is_loopback(remote):
        return ("the terminal is reached from another machine or through a proxy, and without "
                "BCTERMINAL_ALLOW_REMOTE=1 it opens only for this machine's own browser (see the README's Security "
                "section)")
    return None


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
