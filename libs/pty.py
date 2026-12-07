"""The platform's PTY backend and its default shell, behind one interface (`Pty`)."""
import os
import shutil
import sys
from collections.abc import Callable, Sequence
from typing import Protocol


class Pty(Protocol):
    """A running shell on a pseudo-terminal. Every method runs on the event loop."""

    pid: int
    returncode: int | None

    def start(self, on_output: Callable[[bytes], None], on_exit: Callable[[int | None], None]) -> None: ...

    def write(self, data: bytes) -> None: ...

    def resize(self, rows: int, cols: int) -> None: ...

    def pause(self) -> None: ...

    def resume(self) -> None: ...

    async def close(self) -> None: ...

    def kill_now(self) -> None: ...


def default_shell(environ=None) -> tuple[str, ...]:
    """The shell when BCTERMINAL_SHELL is unset. Unix: $SHELL, else the login shell from the password database,
    else /bin/sh. Windows: PowerShell, `pwsh` when on PATH, else `powershell.exe`, as VS Code; else cmd.exe."""
    environ = os.environ if environ is None else environ
    if sys.platform == "win32":
        path = environ.get("PATH")
        for name in ("pwsh", "powershell"):
            found = shutil.which(name, path=path)
            if found:
                return (found,)
        return (environ.get("COMSPEC") or "cmd.exe",)
    shell = environ.get("SHELL", "").strip()
    if shell:
        return (shell,)
    try:
        import pwd

        shell = pwd.getpwuid(os.getuid()).pw_shell
    except (ImportError, KeyError):
        shell = ""
    return (shell or "/bin/sh",)


def spawn(argv: Sequence[str], cwd: str, env: dict[str, str], rows: int, cols: int) -> Pty:
    """Starts argv on a new pseudo-terminal of the given size; start() then begins its I/O."""
    if sys.platform == "win32":
        from .pty_windows import WindowsPty

        return WindowsPty(argv, cwd, env, rows, cols)
    from .pty_unix import UnixPty

    return UnixPty(argv, cwd, env, rows, cols)
