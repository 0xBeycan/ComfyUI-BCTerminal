"""A shell on a pseudo-console (ConPTY, Windows 10 1809 or later), through pywinpty's low-level `PTY`.

pywinpty's `PtyProcess` is not used: it relays the output through a TCP socket it listens for on 127.0.0.1.
Here a thread reads the PTY and hands each piece to the event loop with `call_soon_threadsafe`; the output is
read to its end before the exit is reported; close ends the whole process tree (`taskkill /T /F`).
"""
import asyncio
import codecs
import contextlib
import os
import subprocess
import threading
import time
from collections.abc import Callable, Sequence

CLOSE_GRACE_SECONDS = 2.0
EXIT_STATUS_WAIT_SECONDS = 2.0


def _taskkill() -> str:
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")


class WindowsPty:
    """One shell on its own pseudo-console."""

    def __init__(self, argv: Sequence[str], cwd: str, env: dict[str, str], rows: int, cols: int):
        import winpty  # pywinpty: installed on Windows only (requirements.txt)

        self._error = winpty.WinptyError
        self._pty = winpty.PTY(cols, rows, backend=winpty.Backend.ConPTY)
        cmdline = " " + subprocess.list2cmdline(list(argv[1:])) if len(argv) > 1 else None
        environment = "\0".join(f"{k}={v}" for k, v in env.items()) + "\0"
        if not self._pty.spawn(argv[0], cmdline=cmdline, cwd=cwd, env=environment):
            raise OSError(f"could not start {argv[0]} on a pseudo-console")
        self.pid: int = self._pty.pid or 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._on_output: Callable[[bytes], None] | None = None
        self._on_exit: Callable[[int | None], None] | None = None
        self._running = threading.Event()  # set while reading is wanted; cleared by pause()
        self._running.set()
        self._closing = False
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._exited: asyncio.Future | None = None
        self._thread: threading.Thread | None = None
        self.returncode: int | None = None

    def start(self, on_output: Callable[[bytes], None], on_exit: Callable[[int | None], None]) -> None:
        self._loop = asyncio.get_running_loop()
        self._on_output, self._on_exit = on_output, on_exit
        self._exited = self._loop.create_future()
        self._thread = threading.Thread(target=self._read_all, name=f"bcterminal-read-{self.pid}", daemon=True)
        self._thread.start()

    def _post(self, callback, *args) -> None:
        loop = self._loop
        if loop is None:
            return
        try:
            loop.call_soon_threadsafe(callback, *args)
        except RuntimeError:  # the loop is closed: ComfyUI is shutting down
            pass

    def _read_all(self) -> None:
        """The reader thread: every piece of output to the loop, in order, then the exit."""
        while True:
            self._running.wait()
            try:
                data = self._pty.read(blocking=True)
            except self._error:  # the console is gone
                break
            if data:
                self._post(self._emit, data.encode("utf-8"))
            elif self._pty.iseof() or not self._pty.isalive() or self._closing:
                break
            else:
                time.sleep(0.01)
        deadline = time.monotonic() + EXIT_STATUS_WAIT_SECONDS
        while self._pty.isalive() and time.monotonic() < deadline:
            time.sleep(0.05)
        self._post(self._exit, self._pty.get_exitstatus())

    def _emit(self, data: bytes) -> None:
        if self._on_output is not None:
            self._on_output(data)

    def _exit(self, code: int | None) -> None:
        if self._exited is None or self._exited.done():
            return
        self.returncode = code
        self._exited.set_result(code)
        if self._on_exit is not None:
            self._on_exit(code)

    def pause(self) -> None:
        self._running.clear()

    def resume(self) -> None:
        self._running.set()

    def write(self, data: bytes) -> None:
        text = self._decoder.decode(data)
        if text and self.returncode is None:
            try:
                self._pty.write(text)
            except (self._error, OSError):  # the shell has gone; its exit is on its way to the loop
                return

    def resize(self, rows: int, cols: int) -> None:
        if self.returncode is None:
            self._pty.set_size(cols, rows)

    def _kill_tree(self) -> None:
        if self.pid and self._pty.isalive():
            subprocess.run([_taskkill(), "/T", "/F", "/PID", str(self.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

    async def close(self) -> None:
        """Ends the shell and every process it started, and waits for the reader to finish."""
        self._closing = True
        self._running.set()
        if self.returncode is None:
            await asyncio.to_thread(self._kill_tree)
            if self._exited is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(self._exited), CLOSE_GRACE_SECONDS + EXIT_STATUS_WAIT_SECONDS)
                except asyncio.TimeoutError:
                    pass
        with contextlib.suppress(self._error):
            self._pty.cancel_io()

    def kill_now(self) -> None:
        """Ends the process tree at once, without the loop (atexit)."""
        self._closing = True
        self._running.set()
        self._kill_tree()
