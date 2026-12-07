"""The pack's settings: environment variables read once, at ComfyUI's start.

A value that is wrong does not stop ComfyUI: the pack stays off and its status route says which setting to fix.
"""
import os
import re
import shlex
import sys
from dataclasses import dataclass

MIN_PASSWORD_LENGTH = 12


class SettingsError(ValueError):
    """A setting holds a value the pack cannot use; the message names the setting and what it takes."""


@dataclass(frozen=True)
class Settings:
    allow_remote: bool  # BCTERMINAL_ALLOW_REMOTE=1: on even when ComfyUI listens on a non-loopback address
    proxy_auth: bool  # BCTERMINAL_PROXY_AUTH=1: on, no password: a login proxy on this machine is the door
    password: str | None  # BCTERMINAL_PASSWORD, else None: the pack generates one (libs/security.py)
    allowed_hosts: tuple[str, ...]  # BCTERMINAL_ALLOWED_HOSTS, lower case: public names of a Host-rewriting proxy
    shell: tuple[str, ...] | None  # BCTERMINAL_SHELL split into argv, else None: the platform's default
    max_shells: int  # BCTERMINAL_MAX_SHELLS
    replay_bytes: int  # BCTERMINAL_REPLAY_KIB in bytes: the recent output a reconnect replays
    login_days: int  # BCTERMINAL_LOGIN_DAYS: how long a login lasts, across restarts; 0: until ComfyUI stops
    runpod_pod: str | None = None  # RUNPOD_POD_ID (RunPod sets it in every pod): its proxy names are its pages'


def _flag(environ, name: str) -> bool:
    value = environ.get(name, "").strip()
    if value in ("", "0"):
        return False
    if value == "1":
        return True
    raise SettingsError(f"{name} is {value!r}: set it to 1 to turn it on, or leave it unset")


def _count(environ, name: str, default: int, low: int, high: int) -> int:
    value = environ.get(name, "").strip()
    if not value:
        return default
    try:
        number = int(value)
    except ValueError:
        number = None
    if number is None or not low <= number <= high:
        raise SettingsError(f"{name} is {value!r}: set a whole number from {low} to {high}, or leave it unset")
    return number


def _shell(environ) -> tuple[str, ...] | None:
    value = environ.get("BCTERMINAL_SHELL", "").strip()
    if not value:
        return None
    windows = sys.platform == "win32"
    try:
        # On Windows the path keeps its backslashes (non-POSIX splitting), and a part in double quotes, such as
        # "C:\Program Files\PowerShell\7\pwsh.exe", loses them, as cmd.exe reads it.
        parts = shlex.split(value, posix=not windows)
    except ValueError as error:  # an unclosed quote
        raise SettingsError(f"BCTERMINAL_SHELL cannot be read ({error}): check its quotes") from None
    if windows:
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
    argv = tuple(parts)
    if not argv or not argv[0]:
        raise SettingsError("BCTERMINAL_SHELL is empty after quoting: give the shell's path, then its arguments")
    return argv


def load(environ=None) -> Settings:
    """Reads every BCTERMINAL_* variable; raises SettingsError on the first unusable one."""
    environ = os.environ if environ is None else environ
    password = environ.get("BCTERMINAL_PASSWORD") or None
    if password is not None and len(password) < MIN_PASSWORD_LENGTH:
        raise SettingsError(f"BCTERMINAL_PASSWORD is shorter than {MIN_PASSWORD_LENGTH} characters: set a longer "
                            "one, or leave it unset to have one generated")
    hosts = tuple(h.strip().lower() for h in environ.get("BCTERMINAL_ALLOWED_HOSTS", "").split(",") if h.strip())
    allow_remote = _flag(environ, "BCTERMINAL_ALLOW_REMOTE")
    proxy_auth = _flag(environ, "BCTERMINAL_PROXY_AUTH")
    return Settings(
        allow_remote=allow_remote,
        proxy_auth=proxy_auth,
        password=password,
        allowed_hosts=hosts,
        shell=_shell(environ),
        max_shells=_count(environ, "BCTERMINAL_MAX_SHELLS", 10, 1, 100),
        replay_bytes=_count(environ, "BCTERMINAL_REPLAY_KIB", 256, 0, 16384) * 1024,
        login_days=_count(environ, "BCTERMINAL_LOGIN_DAYS", 30, 0, 365),
        runpod_pod=_runpod_pod(environ),
    )


def _runpod_pod(environ) -> str | None:
    """RunPod's pod id, when the pack runs in a RunPod pod: its proxy (https://<id>-<port>.proxy.runpod.net) hands
    ComfyUI an internal Host, so those names are the pages the Origin check accepts. A value that is not an id is
    ignored: it would only widen that check."""
    pod = environ.get("RUNPOD_POD_ID", "").strip().lower()
    return pod if re.fullmatch(r"[a-z0-9]{1,64}", pod) else None


def shell_environment(environ=None) -> dict[str, str]:
    """The environment a shell starts with: the server's, without the pack's own settings (the password among
    them), and with the terminal type xterm.js speaks."""
    environ = os.environ if environ is None else environ
    env = {k: v for k, v in environ.items() if not k.upper().startswith("BCTERMINAL_")}
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    return env
