"""The terminal's HTTP routes and WebSocket on ComfyUI's own server.

  GET    /bcterminal/status            on or off (and why), logged in or not
  POST   /bcterminal/login             {"password"}: sets the session cookie
  POST   /bcterminal/logout
  GET    /bcterminal/shells            the running shells
  POST   /bcterminal/shells            {"rows", "cols"}: starts a shell
  DELETE /bcterminal/shells/{id}       ends a shell
  GET    /bcterminal/shells/{id}/ws    the shell's WebSocket: binary frames carry PTY bytes both ways; text frames
                                       JSON control messages ({"type": "resize", "rows", "cols"} from the page,
                                       {"type": "exit", "code"} from the server)
  GET    /bcterminal/vendor/{name}     xterm.js, served with its MIME type (vendor/ is outside web/)

ComfyUI serves each route twice, as registered and under /api. Every rule is checked inside the handlers
(`Terminal.guard`, called first by each), never by a middleware keyed on a path.
"""
import atexit
import json
import logging
import os
import sys
from dataclasses import dataclass
from typing import TypedDict

# ty sees the repo root as a folder, not the package ComfyUI imports it as: `..` is above its root.
from ..libs import security, settings  # ty: ignore[import-not-found]
from ..libs.pty import default_shell, spawn  # ty: ignore[import-not-found]
from ..libs.sessions import (  # ty: ignore[import-not-found]
    CLOSE_REPLACED,
    LimitError,
    Registry,
    Session,
    ShellCommand,
)

try:  # ComfyUI has loaded aiohttp by the time it imports the pack
    from aiohttp import WSMsgType, web

    HAS_AIOHTTP = True
except ImportError:  # imported outside ComfyUI, without aiohttp: register_routes() does nothing
    HAS_AIOHTTP = False

log = logging.getLogger("bcterminal")

PACK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(PACK, "vendor")
# The only files the vendor route serves: name -> (path under vendor/, content type). No request value reaches the
# file system: the name only picks an entry here.
VENDOR_FILES = {
    "xterm.mjs": ("xterm/xterm.mjs", "text/javascript"),
    "xterm.css": ("xterm/xterm.css", "text/css"),
    "addon-fit.mjs": ("addon-fit/addon-fit.mjs", "text/javascript"),
}
MAX_MESSAGE = 1024 * 1024  # bytes in one WebSocket frame from the page (a large paste)


class StatusMessage(TypedDict):
    enabled: bool
    reason: str | None
    authenticated: bool


class CreatedMessage(TypedDict):
    id: str
    number: int


# Who may use the terminal: LOCAL, this machine's own browser, without a password (no opt-in); PASSWORD, anyone
# with the password (BCTERMINAL_ALLOW_REMOTE=1); PROXY, the login proxy on this machine (BCTERMINAL_PROXY_AUTH=1).
LOCAL, PASSWORD, PROXY = "local", "password", "proxy"


@dataclass
class Terminal:
    """Everything the routes need, made once at ComfyUI's start."""

    off: str | None  # why the pack is off, or None
    addresses: tuple[str, ...]
    mode: str  # LOCAL, PASSWORD or PROXY
    allowed_hosts: tuple[str, ...]
    cookie: str  # the session cookie's name, with ComfyUI's port: cookies ignore ports
    auth: security.Auth | None  # None: no password (LOCAL, PROXY)
    registry: Registry | None
    runpod_pod: str | None = None  # RUNPOD_POD_ID: this pod's proxy names are its pages (security.check_headers)

    def header_problem(self, request, websocket: bool = False) -> str | None:
        return security.check_headers(request.method, request.headers, self.addresses, self.mode != LOCAL,
                                      self.allowed_hosts, websocket=websocket, runpod_pod=self.runpod_pod)

    def guard(self, request, login: bool = True, websocket: bool = False):
        """The shared check every handler calls first: a refusal response, or None to go on."""
        if self.off is not None:
            return _error(403, self.off)
        problem = self.header_problem(request, websocket) or self.local_problem(request)
        if problem is not None:
            return _error(403, problem)
        if login and not self.logged_in(request):
            return _error(401, "log in to the terminal first")
        return None

    def local_problem(self, request) -> str | None:
        """Why the peer may not use this mode, or None: LOCAL takes this machine's own browser only, PROXY its
        login proxy only."""
        if self.mode == LOCAL:
            return security.local_problem(request.remote, request.headers)
        if self.mode == PROXY:
            return security.proxy_problem(request.remote, request.headers, self.addresses, self.allowed_hosts,
                                          self.runpod_pod)
        return None

    def logged_in(self, request) -> bool:
        if self.auth is None:
            return True  # no password here: local use, or a proxy in front that logs users in
        return self.auth.valid(request.cookies.get(self.cookie))


def _json(data, status: int = 200):
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})


def _error(status: int, message: str):
    return _json({"error": message}, status)


async def _body(request) -> dict:
    try:
        data = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _secure(request) -> bool:
    return request.scheme == "https" or request.headers.get("X-Forwarded-Proto", "").lower() == "https"


class SocketSink:
    """A shell's output to its WebSocket."""

    def __init__(self, ws):
        self.ws = ws

    async def send_output(self, data: bytes) -> None:
        await self.ws.send_bytes(data)

    async def send_exit(self, code: int | None) -> None:
        await self.ws.send_str(json.dumps({"type": "exit", "code": code}))

    async def close(self, code: int, reason: str) -> None:
        await self.ws.close(code=code, message=reason.encode("utf-8"))


async def _control(session: Session, text: str) -> None:
    """A JSON control message from the page; anything else is ignored."""
    try:
        message = json.loads(text)
    except ValueError:
        return
    if isinstance(message, dict) and message.get("type") == "resize":
        try:
            session.resize(message.get("rows"), message.get("cols"))
        except ValueError:
            pass


def add_routes(routes, terminal: Terminal) -> None:
    """Registers the handlers on a RouteTableDef (PromptServer.instance.routes, or a test's)."""

    @routes.get("/bcterminal/status")
    async def status(request):
        problem = terminal.header_problem(request)
        if problem is not None:
            return _error(403, problem)
        reason = terminal.off or terminal.local_problem(request)
        message: StatusMessage = {"enabled": reason is None, "reason": reason,
                                  "authenticated": reason is None and terminal.logged_in(request)}
        return _json(message)

    @routes.post("/bcterminal/login")
    async def login(request):
        refusal = terminal.guard(request, login=False)
        if refusal is not None:
            return refusal
        if terminal.auth is None:
            return _error(400, "the terminal has no password here: nothing to log in to")
        password = (await _body(request)).get("password")
        token = await terminal.auth.login(request.remote or "", password)
        if token is None:
            return _error(403, "wrong password")
        response = _json({"authenticated": True})
        lifetime = int(terminal.auth.lifetime) or None  # None: a session cookie, gone with the browser
        response.set_cookie(terminal.cookie, token, path="/", httponly=True, samesite="Strict",
                            secure=_secure(request), max_age=lifetime)
        return response

    @routes.post("/bcterminal/logout")
    async def logout(request):
        refusal = terminal.guard(request, login=False)
        if refusal is not None:
            return refusal
        if terminal.auth is None:
            return _error(400, "the terminal has no password here: nothing to log out of")
        terminal.auth.logout(request.cookies.get(terminal.cookie))
        response = _json({"authenticated": False})
        response.del_cookie(terminal.cookie, path="/")
        return response

    @routes.get("/bcterminal/shells")
    async def shells(request):
        refusal = terminal.guard(request)
        if refusal is not None:
            return refusal
        assert terminal.registry is not None
        return _json(terminal.registry.list())

    @routes.post("/bcterminal/shells")
    async def create(request):
        refusal = terminal.guard(request)
        if refusal is not None:
            return refusal
        assert terminal.registry is not None
        body = await _body(request)  # only the size is read: the shell comes from the server's settings
        try:
            session = terminal.registry.create(body.get("rows", 24), body.get("cols", 80))
        except ValueError as error:
            return _error(400, str(error))
        except LimitError as error:
            return _error(429, str(error))
        except OSError as error:
            log.error("[BCTerminal] could not start a shell: %s", error)
            return _error(500, f"could not start the shell: {error}")
        message: CreatedMessage = {"id": session.id, "number": session.number}
        return _json(message, 201)

    @routes.delete("/bcterminal/shells/{id}")
    async def delete(request):
        refusal = terminal.guard(request)
        if refusal is not None:
            return refusal
        assert terminal.registry is not None
        if not await terminal.registry.delete(request.match_info["id"]):
            return _error(404, "no such shell")
        return _json({"deleted": True})

    @routes.get("/bcterminal/shells/{id}/ws")
    async def socket(request):
        refusal = terminal.guard(request, websocket=True)
        if refusal is not None:
            return refusal
        assert terminal.registry is not None
        session = terminal.registry.get(request.match_info["id"])
        if session is None:
            return _error(404, "no such shell")
        ws = web.WebSocketResponse(heartbeat=30.0, max_msg_size=MAX_MESSAGE)
        await ws.prepare(request)
        sink = SocketSink(ws)
        await session.attach(sink)
        try:
            async for message in ws:
                if message.type == WSMsgType.BINARY:
                    session.write(message.data)
                elif message.type == WSMsgType.TEXT:
                    await _control(session, message.data)
        finally:
            await session.detach(sink)
        return ws

    @routes.get("/bcterminal/vendor/{name}")
    async def vendor(request):
        refusal = terminal.guard(request, login=False)
        if refusal is not None:
            return refusal
        entry = VENDOR_FILES.get(request.match_info["name"])
        if entry is None:
            return _error(404, "no such file")
        path, content_type = entry
        response = web.FileResponse(os.path.join(VENDOR, path),
                                    headers={"Content-Type": content_type, "Cache-Control": "no-cache"})
        return response


def _comfyui_listen() -> tuple[str, int]:
    from comfy.cli_args import args

    return args.listen or "", args.port


def create(environ=None, listen: str = "127.0.0.1", port: int = 8188, base: str | None = None,
           password_folder: str | None = None) -> Terminal:
    """Reads the settings and makes the pack's state; off (with the reason) when a rule or a setting says so."""
    addresses = security.listen_addresses(listen)
    cookie = f"bcterminal_{port}"

    def off(reason: str) -> Terminal:
        return Terminal(reason, addresses, LOCAL, (), cookie, None, None)

    try:
        config = settings.load(environ)
    except settings.SettingsError as error:
        return off(str(error))
    reason = security.off_reason(addresses, config.allow_remote or config.proxy_auth)
    if reason is not None:
        return off(reason)
    command = ShellCommand(argv=config.shell or default_shell(environ), cwd=base or os.getcwd(),
                           env=settings.shell_environment(environ))
    registry = Registry(command, spawn, config.max_shells, config.replay_bytes)
    if config.proxy_auth:
        # A login proxy on this machine is the door: only it may reach the terminal, and it has logged the
        # user in.
        return Terminal(None, addresses, PROXY, config.allowed_hosts, cookie, None, registry, config.runpod_pod)
    if not config.allow_remote:
        # Local use: ComfyUI listens on loopback only and each request must come from this machine's own browser,
        # not through a proxy (guard). Other machines cannot reach it, and the Host and Origin checks keep web
        # pages from using it: no password.
        return Terminal(None, addresses, LOCAL, (), cookie, None, registry)
    password = config.password
    if password is None:
        if password_folder is None:
            return off("no password: set BCTERMINAL_PASSWORD")
        try:
            password, path = security.generated_password(password_folder)
        except (OSError, ValueError) as error:
            return off(f"the terminal's password file cannot be used: {error}")
        log.info("[BCTerminal] the terminal's password is in %s (readable by this user only)", path)
    lifetime = config.login_days * 86400
    logins = None
    if lifetime and password_folder is not None:
        try:
            logins = security.private_file(password_folder, security.LOGINS_FILE)
        except OSError as error:
            return off(f"the terminal's logins file cannot be used: {error}")
    auth = security.Auth(password, logins, lifetime)
    return Terminal(None, addresses, PASSWORD, config.allowed_hosts, cookie, auth, registry, config.runpod_pod)


def register_routes() -> None:
    """Called by the root __init__: registers the routes on ComfyUI's server; returns at once outside one."""
    if not HAS_AIOHTTP or "server" not in sys.modules:
        return
    from server import PromptServer

    server = getattr(PromptServer, "instance", None)
    if server is None:
        return
    import folder_paths

    listen, port = _comfyui_listen()
    terminal = create(listen=listen, port=port, base=folder_paths.base_path,
                      password_folder=folder_paths.get_system_user_directory("bcterminal"))
    add_routes(server.routes, terminal)
    if terminal.off is not None:
        log.info("[BCTerminal] the terminal is off: %s", terminal.off)
        return
    assert terminal.registry is not None
    end_on_shutdown(server.app, terminal.registry)


def end_on_shutdown(app, registry: Registry) -> None:
    """Every shell ends with ComfyUI: on the app's shutdown, and at exit when the loop never ran it."""

    async def shutdown(_app) -> None:
        await registry.shutdown()

    app.on_shutdown.append(shutdown)
    atexit.register(registry.kill_now)


__all__ = ["CLOSE_REPLACED", "Terminal", "add_routes", "create", "end_on_shutdown", "register_routes"]
