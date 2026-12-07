"""The routes (nodes/terminal.py) on an aiohttp test server that registers them the way ComfyUI 0.47.0's
`PromptServer.add_routes` does: each route under /api, then as registered (written from its behaviour). Every
security rule end to end on both paths, the WebSocket included; a real shell round trip; no child left after the
app shuts down."""
import asyncio
import json
import os
import sys
import time

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from bcterminal.nodes import terminal as node

PASSWORD = "the-terminal-password"
PREFIXES = ["", "/api"]
# The shell for the round trips: the server's own Python, interactive, on every platform.
REPL = (sys.executable, "-q", "-i", "-u")


def comfyui_app(state: node.Terminal) -> web.Application:
    routes = web.RouteTableDef()
    node.add_routes(routes, state)
    app = web.Application()
    api = web.RouteTableDef()
    for route in routes:
        if isinstance(route, web.RouteDef):
            api.route(route.method, "/api" + route.path)(route.handler, **route.kwargs)
    app.add_routes(api)
    app.add_routes(routes)
    return app


def make_state(tmp_path, listen="127.0.0.1", remote=True, **environ) -> node.Terminal:
    """The pack's state; by default under the opt-in with a password (the mode with every rule), else local use."""
    environ = {"PATH": os.environ.get("PATH", ""), "PYTHON_BASIC_REPL": "1",
               **({"BCTERMINAL_ALLOW_REMOTE": "1", "BCTERMINAL_PASSWORD": PASSWORD} if remote else {}), **environ}
    state = node.create(environ, listen=listen, port=8188, base=str(tmp_path),
                        password_folder=str(tmp_path / "__bcterminal"))
    if state.registry is not None:
        state.registry._command = node.ShellCommand(REPL, str(tmp_path), dict(state.registry._command.env))
    return state


class Client:
    """A browser on the same origin as the server (Origin and Host agree), with its cookie jar."""

    def __init__(self, server: TestServer):
        self.server = server
        self.origin = f"http://{server.host}:{server.port}"
        self.session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        self.bodies: list[str] = []

    async def call(self, method, path, body=None, origin=True, **headers):
        if origin:
            headers.setdefault("Origin", self.origin)
        async with self.session.request(method, self.server.make_url(path), json=body, headers=headers) as response:
            text = await response.text()
            self.bodies.append(text + json.dumps(dict(response.headers)))
            return response.status, (json.loads(text) if text and response.content_type == "application/json"
                                     else text), response

    async def login(self, prefix=""):
        status, _, _ = await self.call("POST", f"{prefix}/bcterminal/login", {"password": PASSWORD})
        assert status == 200

    def ws(self, path, origin=True, **headers):
        if origin:
            headers.setdefault("Origin", self.origin)
        return self.session.ws_connect(self.server.make_url(path), headers=headers)

    async def close(self):
        await self.session.close()


def serve(state, test):
    """Runs test(client) against a server of state's routes; shuts the app down after."""
    async def main():
        app = comfyui_app(state)
        if state.registry is not None:
            node.end_on_shutdown(app, state.registry)
        server = TestServer(app, host="127.0.0.1")
        await server.start_server()
        client = Client(server)
        try:
            await test(client)
        finally:
            await client.close()
            await server.close()

    asyncio.run(main())


async def read_until(ws, text: str, timeout=15.0) -> bytes:
    data = bytearray()
    deadline = time.monotonic() + timeout
    while text.encode() not in data:
        message = await ws.receive(timeout=max(deadline - time.monotonic(), 0.01))
        if message.type == aiohttp.WSMsgType.BINARY:
            data += message.data
        elif message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING):
            raise AssertionError(f"closed before {text!r}: {bytes(data)!r}")
    return bytes(data)


@pytest.mark.parametrize("prefix", PREFIXES)
def test_status_and_login_required(tmp_path, prefix):
    async def test(client):
        status, body, _ = await client.call("GET", f"{prefix}/bcterminal/status")
        assert status == 200 and body == {"enabled": True, "reason": None, "authenticated": False}
        assert (await client.call("GET", f"{prefix}/bcterminal/shells"))[0] == 401
        assert (await client.call("POST", f"{prefix}/bcterminal/shells", {"rows": 24, "cols": 80}))[0] == 401
        assert (await client.call("DELETE", f"{prefix}/bcterminal/shells/x"))[0] == 401
        with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
            await client.ws(f"{prefix}/bcterminal/shells/x/ws")
        assert refused.value.status == 401

    serve(make_state(tmp_path), test)


@pytest.mark.parametrize("prefix", PREFIXES)
def test_off_says_why_and_every_other_route_is_403(tmp_path, prefix):
    async def test(client):
        status, body, _ = await client.call("GET", f"{prefix}/bcterminal/status")
        assert status == 200 and body["enabled"] is False and "--listen" in body["reason"]
        for method, path in [("POST", "/login"), ("GET", "/shells"), ("POST", "/shells"), ("DELETE", "/shells/x"),
                             ("GET", "/vendor/xterm.mjs"), ("POST", "/logout")]:
            assert (await client.call(method, f"{prefix}/bcterminal{path}", {"password": PASSWORD}))[0] == 403
        with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
            await client.ws(f"{prefix}/bcterminal/shells/x/ws")
        assert refused.value.status == 403

    serve(make_state(tmp_path, listen="0.0.0.0", remote=False), test)


def test_a_bad_setting_turns_it_off_with_the_setting_named(tmp_path):
    async def test(client):
        _, body, _ = await client.call("GET", "/bcterminal/status")
        assert body["enabled"] is False and "BCTERMINAL_MAX_SHELLS" in body["reason"]

    serve(make_state(tmp_path, BCTERMINAL_MAX_SHELLS="lots"), test)


@pytest.mark.parametrize("prefix", PREFIXES)
def test_login_sets_a_strict_cookie_and_never_returns_the_password(tmp_path, prefix):
    async def test(client):
        status, _, _ = await client.call("POST", f"{prefix}/bcterminal/login", {"password": "nope"})
        assert status == 403
        status, _, response = await client.call("POST", f"{prefix}/bcterminal/login", {"password": PASSWORD})
        assert status == 200
        cookie = response.cookies["bcterminal_8188"]
        assert cookie["httponly"] and cookie["samesite"] == "Strict" and cookie["path"] == "/"
        assert cookie["max-age"] == str(30 * 86400)
        assert (await client.call("GET", f"{prefix}/bcterminal/status"))[1]["authenticated"] is True
        assert (await client.call("GET", f"{prefix}/bcterminal/shells"))[0] == 200
        await client.call("POST", f"{prefix}/bcterminal/logout")
        assert (await client.call("GET", f"{prefix}/bcterminal/shells"))[0] == 401
        assert not any(PASSWORD in body for body in client.bodies)

    serve(make_state(tmp_path), test)


def test_a_login_survives_a_comfyui_restart(tmp_path):
    token = {}

    async def first(client):
        await client.login()
        token["value"] = client.session.cookie_jar.filter_cookies(client.server.make_url("/"))["bcterminal_8188"].value

    async def second(client):
        status, _, _ = await client.call("GET", "/bcterminal/shells", Cookie=f"bcterminal_8188={token['value']}")
        assert status == 200

    serve(make_state(tmp_path), first)
    serve(make_state(tmp_path), second)  # a new process's state: the same password, the same logins file


@pytest.mark.parametrize("prefix", PREFIXES)
def test_local_use_needs_no_password(tmp_path, prefix):
    async def test(client):
        _, body, _ = await client.call("GET", f"{prefix}/bcterminal/status")
        assert body == {"enabled": True, "reason": None, "authenticated": True}
        status, created, _ = await client.call("POST", f"{prefix}/bcterminal/shells", {"rows": 24, "cols": 80})
        assert status == 201
        ws = await client.ws(f"{prefix}/bcterminal/shells/{created['id']}/ws")
        await read_until(ws, ">>>")
        await ws.close()
        assert (await client.call("POST", f"{prefix}/bcterminal/login", {"password": "x"}))[0] == 400
        assert not (tmp_path / "__bcterminal" / "password").exists()  # nothing generated: no password here

    serve(make_state(tmp_path, remote=False), test)


@pytest.mark.parametrize("header", ["X-Forwarded-For", "Forwarded", "X-Real-IP", "X-Forwarded-Host", "CF-Connecting-IP"])
def test_local_use_refuses_whatever_a_proxy_forwards(tmp_path, header):
    # A proxy or tunnel on this machine (nginx, cloudflared, ngrok) reaches ComfyUI on loopback for other machines.
    async def test(client):
        _, body, _ = await client.call("GET", "/bcterminal/status", **{header: "203.0.113.9"})
        assert body["enabled"] is False and "BCTERMINAL_ALLOW_REMOTE" in body["reason"]
        assert (await client.call("GET", "/bcterminal/shells", **{header: "203.0.113.9"}))[0] == 403
        assert (await client.call("POST", "/bcterminal/shells", {}, **{header: "203.0.113.9"}))[0] == 403
        with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
            await client.ws("/bcterminal/shells/x/ws", **{header: "203.0.113.9"})
        assert refused.value.status == 403

    serve(make_state(tmp_path, remote=False), test)


def test_local_use_keeps_the_host_and_origin_checks(tmp_path):
    async def test(client):
        assert (await client.call("GET", "/bcterminal/shells", Host="evil.example"))[0] == 403
        assert (await client.call("POST", "/bcterminal/shells", {}, Origin="http://evil.example"))[0] == 403
        assert (await client.call("POST", "/bcterminal/shells", {}, origin=False))[0] == 403

    serve(make_state(tmp_path, remote=False), test)


# RunPod's proxy hands the container an internal Host while the browser's Origin is the pod's public name.
RUNPOD = {"Host": "100.64.0.7:60123", "Origin": "https://pod1-8188.proxy.runpod.net", "X-Forwarded-For": "203.0.113.9"}


def test_behind_a_login_proxy_one_setting_no_password(tmp_path):
    async def test(client):
        headers = {"Host": "box.example.com", "Origin": "https://box.example.com", "X-Forwarded-For": "203.0.113.9"}
        _, body, _ = await client.call("GET", "/bcterminal/status", **headers)
        assert body == {"enabled": True, "reason": None, "authenticated": True}
        assert (await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80}, **headers))[0] == 201
        assert (await client.call("POST", "/bcterminal/shells", {}, Host="box.example.com",
                                  Origin="https://evil.example"))[0] == 403
        assert (await client.call("POST", "/bcterminal/login", {"password": "x" * 12}, **headers))[0] == 400

    # BCTERMINAL_PROXY_AUTH=1 alone, ComfyUI listening anywhere: the proxy is the door.
    serve(make_state(tmp_path, listen="0.0.0.0", remote=False, BCTERMINAL_PROXY_AUTH="1"), test)


def test_behind_a_login_proxy_a_page_that_points_its_own_name_here_gets_no_shell(tmp_path):
    # DNS rebinding around the proxy: this machine's browser, the page's own name as Host and Origin, no
    # forwarding header.
    rebound = {"Host": "evil.example:8188", "Origin": "http://evil.example:8188"}

    async def test(client):
        _, body, _ = await client.call("GET", "/bcterminal/status", **rebound)
        assert body["enabled"] is False and "X-Forwarded-For" in body["reason"]
        assert (await client.call("GET", "/bcterminal/shells", **rebound))[0] == 403
        assert (await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80}, **rebound))[0] == 403
        # A shell the user started through the proxy: the page cannot attach to it.
        status, created, _ = await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80})
        assert status == 201
        with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
            await client.ws(f"/bcterminal/shells/{created['id']}/ws", **rebound)
        assert refused.value.status == 403

    serve(make_state(tmp_path, remote=False, BCTERMINAL_PROXY_AUTH="1"), test)


def test_behind_a_host_rewriting_proxy_the_public_name_is_allowed(tmp_path):
    async def test(client):
        status, body, _ = await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80}, **RUNPOD)
        assert status == 201
        ws = await client.ws(f"/bcterminal/shells/{body['id']}/ws", **RUNPOD)
        await ws.send_bytes(b"print(6 * 7)\r")
        await read_until(ws, "42")
        await ws.close()

    serve(make_state(tmp_path, remote=False, BCTERMINAL_PROXY_AUTH="1",
                     BCTERMINAL_ALLOWED_HOSTS="pod1-8188.proxy.runpod.net"), test)


def test_behind_a_host_rewriting_proxy_without_the_name_the_refusal_says_what_to_set(tmp_path):
    async def test(client):
        status, body, _ = await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80}, **RUNPOD)
        assert status == 403 and "BCTERMINAL_ALLOWED_HOSTS" in body["error"]

    serve(make_state(tmp_path, remote=False, BCTERMINAL_PROXY_AUTH="1"), test)


def test_in_a_runpod_pod_the_proxy_setting_alone_is_enough(tmp_path):
    async def test(client):
        status, body, _ = await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80}, **RUNPOD)
        assert status == 201
        ws = await client.ws(f"/bcterminal/shells/{body['id']}/ws", **RUNPOD)
        await ws.close()

    serve(make_state(tmp_path, remote=False, BCTERMINAL_PROXY_AUTH="1", RUNPOD_POD_ID="pod1"), test)


def test_the_password_mode_works_behind_a_host_rewriting_proxy(tmp_path):
    async def test(client):
        assert (await client.call("POST", "/bcterminal/login", {"password": PASSWORD}, **RUNPOD))[0] == 200
        assert (await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80}, **RUNPOD))[0] == 201

    serve(make_state(tmp_path, BCTERMINAL_ALLOWED_HOSTS="pod1-8188.proxy.runpod.net"), test)


def test_generated_password_is_in_no_response_and_no_log(tmp_path, caplog, capsys):
    import logging

    with caplog.at_level(logging.DEBUG):
        state = node.create({"PATH": os.environ.get("PATH", ""), "BCTERMINAL_ALLOW_REMOTE": "1"}, base=str(tmp_path),
                            password_folder=str(tmp_path / "__bcterminal"))
    password = (tmp_path / "__bcterminal" / "password").read_text().strip()
    assert state.off is None and str(tmp_path / "__bcterminal") in caplog.text
    captured = capsys.readouterr()
    assert password not in caplog.text + captured.out + captured.err

    async def test(client):
        await client.call("GET", "/bcterminal/status")
        await client.call("POST", "/bcterminal/login", {"password": "wrong-password"})
        assert not any(password in body for body in client.bodies)

    serve(state, test)


@pytest.mark.parametrize("prefix", PREFIXES)
def test_host_origin_and_fetch_site_are_checked_on_every_route(tmp_path, prefix):
    async def test(client):
        await client.login(prefix)
        # DNS rebinding: a page on another name reaching this server has no login cookie there.
        async with aiohttp.ClientSession() as stranger:
            rebound = {"Host": "evil.example", "Origin": "http://evil.example"}
            async with stranger.post(client.server.make_url(f"{prefix}/bcterminal/shells"), json={},
                                     headers=rebound) as response:
                assert response.status == 401
        assert (await client.call("POST", f"{prefix}/bcterminal/shells", {}, Origin="http://evil.example"))[0] == 403
        assert (await client.call("POST", f"{prefix}/bcterminal/shells", {}, origin=False))[0] == 403
        assert (await client.call("POST", f"{prefix}/bcterminal/login", {"password": PASSWORD}, origin=False))[0] == 403
        assert (await client.call("DELETE", f"{prefix}/bcterminal/shells/x", origin=False))[0] == 403
        assert (await client.call("GET", f"{prefix}/bcterminal/shells", **{"Sec-Fetch-Site": "cross-site"}))[0] == 403
        _, created, _ = await client.call("POST", f"{prefix}/bcterminal/shells", {"rows": 24, "cols": 80})
        path = f"{prefix}/bcterminal/shells/{created['id']}/ws"
        for headers in ({"origin": False}, {"Origin": "http://evil.example"}, {"Host": "evil.example"}):
            with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
                await client.ws(path, **headers)
            assert refused.value.status == 403

    serve(make_state(tmp_path), test)


def test_no_command_is_taken_from_a_request(tmp_path):
    marker = tmp_path / "pwned"

    async def test(client):
        await client.login()
        body = {"rows": 24, "cols": 80, "command": f"touch {marker}", "shell": "/bin/sh",
                "argv": ["/bin/sh", "-c", f"touch {marker}"], "cwd": "/", "env": {"X": "1"}}
        status, _, _ = await client.call("POST", "/bcterminal/shells", body)
        assert status == 201
        assert spawned == [(REPL, str(tmp_path))]
        await asyncio.sleep(0.5)
        assert not marker.exists()

    state = make_state(tmp_path)
    spawned = []
    spawn = state.registry._spawn

    def recording(argv, cwd, env, rows, cols):
        spawned.append((tuple(argv), cwd))
        return spawn(argv, cwd, env, rows, cols)

    state.registry._spawn = recording
    serve(state, test)


def test_sizes_and_the_cap_are_checked(tmp_path):
    async def test(client):
        await client.login()
        assert (await client.call("POST", "/bcterminal/shells", {"rows": 0, "cols": 80}))[0] == 400
        assert (await client.call("POST", "/bcterminal/shells", {"rows": "24", "cols": 80}))[0] == 400
        assert (await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80}))[0] == 201
        status, body, _ = await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80})
        assert status == 429 and "BCTERMINAL_MAX_SHELLS" in body["error"]

    serve(make_state(tmp_path, BCTERMINAL_MAX_SHELLS="1"), test)


@pytest.mark.parametrize("prefix", PREFIXES)
def test_a_shell_round_trip_over_the_socket(tmp_path, prefix):
    async def test(client):
        await client.login(prefix)
        _, created, _ = await client.call("POST", f"{prefix}/bcterminal/shells", {"rows": 24, "cols": 80})
        _, listed, _ = await client.call("GET", f"{prefix}/bcterminal/shells")
        assert listed == [{"id": created["id"], "number": 1}]
        ws = await client.ws(f"{prefix}/bcterminal/shells/{created['id']}/ws")
        await read_until(ws, ">>>")
        await ws.send_bytes(b"print(6*7)\r")
        await read_until(ws, "42")
        await ws.send_str(json.dumps({"type": "resize", "rows": 30, "cols": 100}))
        await ws.send_str("not json")
        await ws.send_bytes(b"import shutil; print('SIZE', shutil.get_terminal_size())\r")
        await read_until(ws, "columns=100, lines=30")
        await ws.send_bytes(b"raise SystemExit(5)\r")
        while True:
            message = await ws.receive(timeout=15)
            if message.type == aiohttp.WSMsgType.TEXT:
                assert json.loads(message.data) == {"type": "exit", "code": 5}
                break
        assert (await ws.receive(timeout=15)).type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED)
        assert (await client.call("GET", f"{prefix}/bcterminal/shells"))[1] == []

    serve(make_state(tmp_path), test)


def test_reconnect_replays_and_a_second_page_takes_the_shell(tmp_path):
    async def test(client):
        await client.login()
        _, created, _ = await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80})
        path = f"/bcterminal/shells/{created['id']}/ws"
        first = await client.ws(path)
        await read_until(first, ">>>")
        await first.send_bytes(b"print('REPLAY', 2*21)\r")
        await read_until(first, "REPLAY 42")
        second = await client.ws(path)
        assert b"REPLAY 42" in await read_until(second, "REPLAY 42")
        closing = await first.receive(timeout=10)
        while closing.type == aiohttp.WSMsgType.BINARY:
            closing = await first.receive(timeout=10)
        assert closing.type == aiohttp.WSMsgType.CLOSE and closing.data == node.CLOSE_REPLACED
        await second.send_bytes(b"print('ONLY', 'SECOND')\r")
        await read_until(second, "ONLY SECOND")
        status, _, _ = await client.call("DELETE", f"/bcterminal/shells/{created['id']}")
        assert status == 200
        assert (await client.call("DELETE", f"/bcterminal/shells/{created['id']}"))[0] == 404

    serve(make_state(tmp_path), test)


def test_unknown_ids_are_404(tmp_path):
    async def test(client):
        await client.login()
        assert (await client.call("DELETE", "/bcterminal/shells/nope"))[0] == 404
        with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
            await client.ws("/bcterminal/shells/nope/ws")
        assert refused.value.status == 404

    serve(make_state(tmp_path), test)


@pytest.mark.parametrize("prefix", PREFIXES)
def test_vendor_files_are_served_as_javascript_and_nothing_else(tmp_path, prefix):
    async def test(client):
        status, body, response = await client.call("GET", f"{prefix}/bcterminal/vendor/xterm.mjs")
        assert status == 200 and response.content_type == "text/javascript" and "Terminal" in body
        _, _, response = await client.call("GET", f"{prefix}/bcterminal/vendor/addon-fit.mjs")
        assert response.content_type == "text/javascript"
        _, _, response = await client.call("GET", f"{prefix}/bcterminal/vendor/xterm.css")
        assert response.content_type == "text/css"
        for name in ["LICENSE", "..%2F__init__.py", "xterm.mjs.map", "%2e%2e%2fsettings.py"]:
            assert (await client.call("GET", f"{prefix}/bcterminal/vendor/{name}"))[0] == 404

    serve(make_state(tmp_path), test)


def test_no_child_left_after_the_app_shuts_down(tmp_path):
    pids = []

    async def test(client):
        await client.login()
        for _ in range(2):
            _, created, _ = await client.call("POST", "/bcterminal/shells", {"rows": 24, "cols": 80})
            pids.append(state.registry.get(created["id"]).pty.pid)

    state = make_state(tmp_path)
    serve(state, test)
    assert state.registry.list() == []
    for pid in pids:
        if sys.platform == "win32":
            continue  # pid reuse makes a check by pid unsound there; the backend's own tests cover it
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
