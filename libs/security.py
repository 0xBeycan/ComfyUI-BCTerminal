"""The security rules, ComfyUI-free: when the pack is on, its password, the login and its slowdown, the session
tokens, and the Host / Origin / Sec-Fetch-Site checks every request passes before anything else.
"""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
import re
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


def off_reason(addresses: Iterable[str], opt_in: bool) -> str | None:
    """Why the pack is off, or None when it is on: on when every listen address is loopback, or under an opt-in
    (BCTERMINAL_ALLOW_REMOTE=1 or BCTERMINAL_PROXY_AUTH=1)."""
    addresses = list(addresses)
    if opt_in:
        return None
    if not addresses:
        return "ComfyUI's listen address is unknown: start it with --listen 127.0.0.1"
    remote = [a for a in addresses if not is_loopback(a)]
    if remote:
        return (f"ComfyUI listens on {', '.join(remote)}, which other machines can reach. The terminal is on only "
                "when ComfyUI listens on loopback addresses (--listen 127.0.0.1), with BCTERMINAL_ALLOW_REMOTE=1 "
                "(a password), or with BCTERMINAL_PROXY_AUTH=1 behind a login proxy on this machine; set before "
                "ComfyUI starts (see the README's Security section first)")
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


def _forwarded(headers: Mapping[str, str]) -> bool:
    """The request carries a header that a reverse proxy or tunnel adds."""
    return any(header in headers for header in FORWARDING_HEADERS)


def local_problem(remote: str | None, headers: Mapping[str, str]) -> str | None:
    """Why a request without a password is refused, or None: it must come from this machine (a loopback peer)
    and not through a proxy or tunnel that forwards other machines' requests."""
    if _forwarded(headers) or not remote or not is_loopback(remote):
        return ("the terminal is reached from another machine or through a proxy, and without "
                "BCTERMINAL_ALLOW_REMOTE=1 it opens only for this machine's own browser (see the README's Security "
                "section)")
    return None


def proxy_problem(remote: str | None, headers: Mapping[str, str], addresses: Iterable[str],
                  allowed_hosts: Iterable[str], runpod_pod: str | None = None) -> str | None:
    """Why a request is refused under BCTERMINAL_PROXY_AUTH=1, or None. It must come from the proxy, which runs on
    this machine (a loopback peer): a request that reaches ComfyUI around the proxy never had the proxy's login.
    And a request for a Host the terminal does not know (_known_host) must carry the proxy's mark, a forwarding
    header: every login proxy adds one (X-Forwarded-For and the like), while a web page that points its own name at
    this machine (DNS rebinding) reaches ComfyUI from this machine's browser without one, and its WebSocket cannot
    add a header, so it never reaches a shell. A Host the terminal knows needs no mark: a bare nginx proxy_pass
    rewrites it to 127.0.0.1 and adds none."""
    if not remote or not is_loopback(remote):
        return ("with BCTERMINAL_PROXY_AUTH=1 the terminal answers only its login proxy on this machine, and this "
                "request came from another one: have ComfyUI listen on 127.0.0.1 behind the proxy, or use "
                "BCTERMINAL_ALLOW_REMOTE=1 and its password instead")
    name = _hostname(headers.get("Host", ""))
    if not _known_host(name, addresses, allowed_hosts, runpod_pod) and not _forwarded(headers):
        return (f"with BCTERMINAL_PROXY_AUTH=1 a request for {name} must come through the login proxy, and this one "
                f"carries no X-Forwarded-For: open the terminal through the proxy, have the proxy send "
                f"X-Forwarded-For, or add {name} to BCTERMINAL_ALLOWED_HOSTS")
    return None


# --- Host, Origin, Sec-Fetch-Site ------------------------------------------------------------------------------

def _hostname(host: str) -> str:
    """The name or address of a Host header value, without its port, lower case."""
    parsed = urllib.parse.urlsplit("//" + host.strip())
    try:
        return (parsed.hostname or "").lower()
    except ValueError:
        return ""


def _runpod_page(name: str, pod: str | None) -> bool:
    """name is one of this RunPod pod's proxy names, https://<pod>-<port>.proxy.runpod.net."""
    return pod is not None and re.fullmatch(rf"{re.escape(pod)}-[0-9]{{1,5}}\.proxy\.runpod\.net", name) is not None


def _known_host(name: str, addresses: Iterable[str], allowed_hosts: Iterable[str] = (),
                runpod_pod: str | None = None) -> bool:
    """name (a Host's, without its port) is one the terminal's page is opened at: a loopback name or address, one
    of ComfyUI's listen addresses (a wildcard is not a name), a name in BCTERMINAL_ALLOWED_HOSTS, or one of this
    RunPod pod's proxy names. A page on another name pointing at this machine (DNS rebinding) is not."""
    listen = {a for a in addresses if a not in ("0.0.0.0", "::")}
    return is_loopback(name) or name in listen or name in set(allowed_hosts) or _runpod_page(name, runpod_pod)


def check_headers(method: str, headers: Mapping[str, str], addresses: Iterable[str], opt_in: bool,
                  allowed_hosts: Iterable[str], websocket: bool = False, runpod_pod: str | None = None) -> str | None:
    """Why a request is refused, or None. ComfyUI's own origin check is not relied on: it acts only on a loopback
    Host and --enable-cors-header replaces it.
      - Local use (no opt-in, no password): the Host is a loopback name or address or one of ComfyUI's listen
        addresses, so a page on another name pointing at this machine (DNS rebinding) is refused; an Origin,
        when sent, names the same host and port as the Host.
      - Under an opt-in the Host is not limited here, since a proxy may rewrite it (RunPod's hands ComfyUI an
        internal one): under BCTERMINAL_ALLOW_REMOTE=1 the login stops DNS rebinding (a page on another name has
        no login there), under BCTERMINAL_PROXY_AUTH=1 the proxy's mark does (proxy_problem). An Origin, when
        sent, names the same host and port as the Host, a name in BCTERMINAL_ALLOWED_HOSTS (the public name of a
        proxy that rewrites the Host), or, in a RunPod pod, one of that pod's own proxy names.
      - A WebSocket upgrade, a POST or a DELETE without an Origin is refused: browsers always send it there.
      - Sec-Fetch-Site, when sent, is same-origin."""
    host = headers.get("Host", "").strip().lower()
    name = _hostname(host)
    if not name:
        return "the request has no Host header"
    if not opt_in and not _known_host(name, addresses):
        return (f"the host {name} is not one the terminal answers on without a password: open ComfyUI at a "
                "loopback address (see the README's Security section for remote use)")
    origin = headers.get("Origin")
    if origin is None:
        if websocket or method.upper() not in ("GET", "HEAD"):
            return "the request has no Origin header"
    else:
        parsed = urllib.parse.urlsplit(origin)
        if parsed.scheme not in ("http", "https"):
            return "the request comes from another site (its Origin is not a web page)"
        page = _hostname(parsed.netloc)
        named = page in set(allowed_hosts) or _runpod_page(page, runpod_pod)
        if parsed.netloc.lower() != host and not (opt_in and named):
            hint = (f": if this is the terminal's own page behind a proxy that rewrites the Host, add "
                    f"{page} to BCTERMINAL_ALLOWED_HOSTS") if opt_in else ""
            return f"the request comes from another site (its Origin does not match the Host){hint}"
    fetch_site = headers.get("Sec-Fetch-Site")
    if fetch_site is not None and fetch_site != "same-origin":
        return "the request comes from another site (Sec-Fetch-Site)"
    return None
