"""The security rules (libs/security.py) and the settings (libs/settings.py), one test per rule."""
import asyncio
import logging
import os
import stat
import sys
from pathlib import Path

import pytest
from bcterminal.libs import security, settings

# --- Settings --------------------------------------------------------------------------------------------------

def test_settings_defaults():
    config = settings.load({})
    assert config == settings.Settings(allow_remote=False, proxy_auth=False, password=None, allowed_hosts=(), shell=None,
                                       max_shells=10, replay_bytes=256 * 1024, login_days=30)


def test_settings_read_every_variable():
    config = settings.load({"BCTERMINAL_ALLOW_REMOTE": "1", "BCTERMINAL_PASSWORD": "correct horse battery",
                            "BCTERMINAL_ALLOWED_HOSTS": " Box.Example.com, other ", "BCTERMINAL_SHELL": "/bin/zsh -l",
                            "BCTERMINAL_MAX_SHELLS": "3", "BCTERMINAL_REPLAY_KIB": "64", "BCTERMINAL_LOGIN_DAYS": "0"})
    assert config.allow_remote and config.password == "correct horse battery"
    assert config.allowed_hosts == ("box.example.com", "other")
    assert config.shell == ("/bin/zsh", "-l") and config.max_shells == 3 and config.replay_bytes == 64 * 1024
    assert config.login_days == 0


@pytest.mark.parametrize("environ", [
    {"BCTERMINAL_ALLOW_REMOTE": "yes"},
    {"BCTERMINAL_PASSWORD": "short"},
    {"BCTERMINAL_MAX_SHELLS": "0"},
    {"BCTERMINAL_MAX_SHELLS": "many"},
    {"BCTERMINAL_REPLAY_KIB": "-1"},
    {"BCTERMINAL_LOGIN_DAYS": "366"},
    {"BCTERMINAL_SHELL": '""'},
    {"BCTERMINAL_SHELL": "'/bin/sh"},
])
def test_settings_refuse_bad_values_by_name(environ):
    with pytest.raises(settings.SettingsError, match=next(iter(environ))):
        settings.load(environ)


def test_a_quoted_shell_path_keeps_its_spaces():
    config = settings.load({"BCTERMINAL_SHELL": '"/opt/my shell/sh" -l'})
    assert config.shell == ("/opt/my shell/sh", "-l")


def test_shell_environment_drops_the_packs_settings():
    env = settings.shell_environment({"PATH": "/bin", "BCTERMINAL_PASSWORD": "secret-secret-1", "bcterminal_x": "1"})
    assert env == {"PATH": "/bin", "TERM": "xterm-256color", "COLORTERM": "truecolor"}


# --- On only on loopback, unless opted in ----------------------------------------------------------------------

@pytest.mark.parametrize("listen", ["127.0.0.1", "::1", "localhost", "127.0.0.1,::1", "127.2.2.2"])
def test_on_when_every_listen_address_is_loopback(listen):
    assert security.off_reason(security.listen_addresses(listen), opt_in=False) is None


@pytest.mark.parametrize("listen", ["0.0.0.0", "0.0.0.0,::", "127.0.0.1,192.168.1.5", "example.com", ""])
def test_off_otherwise_with_the_reason(listen):
    reason = security.off_reason(security.listen_addresses(listen), opt_in=False)
    assert reason and "--listen" in reason


def test_the_opt_in_turns_it_on():
    assert security.off_reason(["0.0.0.0"], opt_in=True) is None


def test_proxy_auth_alone_is_an_opt_in():
    config = settings.load({"BCTERMINAL_PROXY_AUTH": "1"})
    assert config.proxy_auth and not config.allow_remote


def proxy(remote="127.0.0.1", addresses=("127.0.0.1",), allowed=(), runpod_pod=None, **headers):
    headers = {k.replace("_", "-"): v for k, v in headers.items()}
    return security.proxy_problem(remote, headers, addresses, allowed, runpod_pod)


def test_proxy_mode_answers_only_a_proxy_on_this_machine():
    assert proxy(Host="127.0.0.1:8188") is None
    assert proxy("::1", Host="127.0.0.1:8188") is None
    assert "BCTERMINAL_PROXY_AUTH" in proxy("203.0.113.9", Host="127.0.0.1:8188", X_Forwarded_For="203.0.113.9")
    assert proxy(None, Host="127.0.0.1:8188")


def test_proxy_mode_refuses_a_page_that_points_its_own_name_here():
    # DNS rebinding: this machine's browser reaches ComfyUI straight, around the proxy, for the page's own name,
    # with no forwarding header (and a WebSocket cannot add one).
    refused = proxy(Host="evil.example:8188")
    assert refused and "X-Forwarded-For" in refused and "evil.example" in refused
    # Through the proxy: it adds its mark, whatever Host it keeps or makes (Caddy keeps it, RunPod's is internal).
    assert proxy(Host="evil.example:8188", X_Forwarded_For="203.0.113.9") is None
    assert proxy(Host="100.64.0.7:60123", Forwarded="for=203.0.113.9") is None
    # A Host the terminal knows needs no mark: a bare nginx proxy_pass rewrites it to 127.0.0.1 and adds none.
    assert proxy(Host="127.0.0.1:8188") is None
    assert proxy(Host="localhost:8188") is None
    assert proxy(Host="comfy.example.com", allowed=("comfy.example.com",)) is None
    assert proxy(Host="pod1-8188.proxy.runpod.net", runpod_pod="pod1") is None
    assert proxy(Host="0.0.0.0:8188", addresses=("0.0.0.0",))  # a wildcard is not a name


# --- The password ----------------------------------------------------------------------------------------------

def test_generated_password_is_kept_private_and_reused(tmp_path, caplog, capsys):
    folder = tmp_path / "__bcterminal"
    with caplog.at_level(logging.DEBUG):
        password, path = security.generated_password(str(folder))
        again, _ = security.generated_password(str(folder))
    assert again == password and len(password) >= 12
    assert path == os.path.realpath(folder / "password")
    if sys.platform != "win32":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    captured = capsys.readouterr()
    assert password not in caplog.text and password not in captured.out + captured.err


if sys.platform != "win32":  # symlinks need admin rights on Windows; collected elsewhere, never skipped
    def test_generated_password_refuses_a_link_out_of_its_folder(tmp_path):
        folder = tmp_path / "__bcterminal"
        folder.mkdir()
        outside = tmp_path / "elsewhere"
        outside.write_text("x" * 20)
        (folder / "password").symlink_to(outside)
        with pytest.raises(PermissionError):
            security.generated_password(str(folder))


def test_an_unusable_password_file_says_what_to_do(tmp_path):
    folder = tmp_path / "__bcterminal"
    folder.mkdir()
    (folder / "password").write_text("\n")
    with pytest.raises(ValueError, match="delete it"):
        security.generated_password(str(folder))


# --- Login -----------------------------------------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.slept = []

    async def sleep(self, seconds):
        self.slept.append(seconds)


def test_login_issues_a_token_only_for_the_password():
    async def main():
        auth = security.Auth("the right password")
        assert await auth.login("1.1.1.1", "the wrong password") is None
        assert await auth.login("1.1.1.1", None) is None
        assert await auth.login("1.1.1.1", ["the right password"]) is None
        token = await auth.login("1.1.1.1", "the right password")
        assert token and auth.valid(token)
        assert not auth.valid(token + "x") and not auth.valid("") and not auth.valid(None)
        auth.logout(token)
        assert not auth.valid(token)

    asyncio.run(main())


def test_wrong_passwords_slow_down_per_client_and_in_total():
    async def main():
        clock = Clock()
        auth = security.Auth("the right password", sleep=clock.sleep)
        for _ in range(4):
            await auth.login("1.1.1.1", "wrong")
        assert clock.slept == [0.5, 1.0, 2.0]  # the first try waits nothing
        assert auth.delay("2.2.2.2") == 4.0  # counted in total too: behind a proxy every client is one address
        for _ in range(20):
            await auth.login("1.1.1.1", "wrong")
        assert auth.delay("1.1.1.1") == security.FAILURE_DELAY_CAP
        assert await auth.login("1.1.1.1", "the right password")
        assert auth.delay("1.1.1.1") == 0 and auth.delay("2.2.2.2") == 0  # a success resets it

    asyncio.run(main())


def test_logins_are_checked_one_at_a_time():
    async def main():
        running = []
        peak = []

        async def sleep(seconds):
            running.append(1)
            peak.append(len(running))
            await asyncio.sleep(0.01)
            running.pop()

        auth = security.Auth("the right password", sleep=sleep)
        await auth.login("1.1.1.1", "wrong")
        await asyncio.gather(*(auth.login("1.1.1.1", "wrong") for _ in range(5)))
        assert max(peak) == 1

    asyncio.run(main())


class Now:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def test_a_login_outlives_a_restart_until_it_expires(tmp_path):
    async def main():
        now = Now()
        logins = security.private_file(str(tmp_path / "__bcterminal"), security.LOGINS_FILE)
        token = await security.Auth("the right password", logins, 3600, now=now).login("a", "the right password")
        restarted = security.Auth("the right password", logins, 3600, now=now)
        assert restarted.valid(token)
        if sys.platform != "win32":
            assert stat.S_IMODE(os.stat(logins).st_mode) == 0o600
        stored = await asyncio.to_thread(Path(logins).read_text, encoding="utf-8")
        assert token not in stored and "the right password" not in stored
        now.t += 3601
        assert not restarted.valid(token)
        assert not security.Auth("the right password", logins, 3600, now=now).valid(token)

    asyncio.run(main())


def test_a_new_password_ends_every_login(tmp_path):
    async def main():
        logins = security.private_file(str(tmp_path), security.LOGINS_FILE)
        token = await security.Auth("the right password", logins, 3600).login("a", "the right password")
        assert not security.Auth("another long password", logins, 3600).valid(token)

    asyncio.run(main())


def test_logout_is_kept_across_a_restart(tmp_path):
    async def main():
        logins = security.private_file(str(tmp_path), security.LOGINS_FILE)
        auth = security.Auth("the right password", logins, 3600)
        token = await auth.login("a", "the right password")
        auth.logout(token)
        assert not security.Auth("the right password", logins, 3600).valid(token)

    asyncio.run(main())


def test_without_a_lifetime_nothing_is_written(tmp_path):
    async def main():
        logins = str(tmp_path / "logins.json")
        auth = security.Auth("the right password", logins, 0)
        assert auth.valid(await auth.login("a", "the right password"))
        assert not os.path.exists(logins)

    asyncio.run(main())


def test_a_broken_logins_file_is_ignored(tmp_path):
    logins = tmp_path / "logins.json"
    for content in ["not json", "[]", '{"logins": [["zz", 1e12]]}', '{"logins": 5}']:
        logins.write_text(content)
        assert not security.Auth("the right password", str(logins), 3600).valid("anything")


def test_tokens_are_bounded():
    async def main():
        auth = security.Auth("the right password")
        first = await auth.login("a", "the right password")
        for _ in range(security.TOKEN_LIMIT):
            await auth.login("a", "the right password")
        assert not auth.valid(first)

    asyncio.run(main())


# --- Host, Origin, Sec-Fetch-Site ------------------------------------------------------------------------------

LOOPBACK = ("127.0.0.1",)


def check(method="GET", websocket=False, addresses=LOOPBACK, opt_in=False, allowed=(), runpod_pod=None, **headers):
    headers = {k.replace("_", "-"): v for k, v in headers.items()}
    return security.check_headers(method, headers, addresses, opt_in, allowed, websocket=websocket,
                                  runpod_pod=runpod_pod)


def test_host_must_be_loopback_or_a_listen_address():
    assert check(Host="127.0.0.1:8188") is None
    assert check(Host="localhost:8188") is None
    assert check(Host="[::1]:8188") is None
    assert check(Host="evil.example:8188")  # DNS rebinding
    assert check() == "the request has no Host header"
    assert check(Host="10.0.0.5:8188", addresses=("10.0.0.5",)) is None
    assert check(Host="0.0.0.0:8188", addresses=("0.0.0.0",))  # a wildcard is not a name


def test_under_an_opt_in_the_host_is_left_to_the_login_or_the_proxy_mark():
    # A proxy may rewrite the Host (RunPod's hands ComfyUI an internal one). DNS rebinding is stopped by the
    # password's login (a page on another name has none there) or by the proxy's mark (proxy_problem): the Host
    # is not limited here, the Origin still is.
    assert check(Host="box.example.com", opt_in=True) is None
    assert check("POST", Host="box.example.com", Origin="https://box.example.com", opt_in=True) is None
    assert check("POST", Host="box.example.com", Origin="https://evil.example", opt_in=True)


def test_allowed_hosts_name_the_page_behind_a_host_rewriting_proxy():
    runpod = {"Host": "100.64.0.7:60123", "Origin": "https://pod1-8188.proxy.runpod.net"}
    refused = check("POST", opt_in=True, **runpod)
    assert refused and "add pod1-8188.proxy.runpod.net to BCTERMINAL_ALLOWED_HOSTS" in refused
    assert check("POST", opt_in=True, allowed=("pod1-8188.proxy.runpod.net",), **runpod) is None
    assert check(websocket=True, opt_in=True, allowed=("pod1-8188.proxy.runpod.net",), **runpod) is None
    assert check("POST", opt_in=True, allowed=("pod1-8188.proxy.runpod.net",), Host="100.64.0.7:60123",
                 Origin="https://pod1-8188.proxy.runpod.net.evil.example")
    # Without an opt-in the names count for nothing: local use has no login to stop DNS rebinding.
    assert check("POST", allowed=("pod1-8188.proxy.runpod.net",), **runpod)


def test_in_a_runpod_pod_its_own_proxy_names_need_no_setting():
    runpod = {"Host": "100.64.0.7:60123"}
    assert check("POST", opt_in=True, runpod_pod="pod1", Origin="https://pod1-8188.proxy.runpod.net", **runpod) is None
    assert check(websocket=True, opt_in=True, runpod_pod="pod1", Origin="https://pod1-3000.proxy.runpod.net",
                 **runpod) is None
    for other in ("https://pod2-8188.proxy.runpod.net", "https://xpod1-8188.proxy.runpod.net",
                  "https://pod1-8188.proxy.runpod.net.evil.example", "https://pod1-x.proxy.runpod.net"):
        assert check("POST", opt_in=True, runpod_pod="pod1", Origin=other, **runpod), other
    assert check("POST", runpod_pod="pod1", Origin="https://pod1-8188.proxy.runpod.net", **runpod)  # no opt-in


@pytest.mark.parametrize(("value", "pod"), [("ab12cd34", "ab12cd34"), (" AB12 ", "ab12"), ("", None),
                                            ("a.b", None), ("x" * 65, None)])
def test_the_runpod_pod_id_is_read_only_when_it_is_an_id(value, pod):
    assert settings.load({"RUNPOD_POD_ID": value}).runpod_pod == pod


def test_origin_must_match_the_host():
    assert check(Host="127.0.0.1:8188", Origin="http://127.0.0.1:8188") is None
    assert check(Host="127.0.0.1:8188", Origin="http://127.0.0.1:9999")
    assert check(Host="127.0.0.1:8188", Origin="http://evil.example")
    assert check(Host="127.0.0.1:8188", Origin="null")


def test_state_changes_and_the_upgrade_need_an_origin():
    assert check("POST", Host="127.0.0.1:8188")
    assert check("DELETE", Host="127.0.0.1:8188")
    assert check(websocket=True, Host="127.0.0.1:8188")
    assert check("POST", Host="127.0.0.1:8188", Origin="http://127.0.0.1:8188") is None


def test_sec_fetch_site_must_be_same_origin():
    assert check(Host="127.0.0.1:8188", Sec_Fetch_Site="same-origin") is None
    assert check(Host="127.0.0.1:8188", Sec_Fetch_Site="same-site")
    assert check(Host="127.0.0.1:8188", Sec_Fetch_Site="cross-site")
