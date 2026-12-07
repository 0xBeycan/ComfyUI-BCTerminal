"""A shell on a pseudo-terminal, on Linux and macOS.

Spawn method (CLAUDE.md, step 1): `subprocess.Popen` on the slave of `pty.openpty()` with
`start_new_session=True`, through a standard-library helper that makes the slave its controlling terminal
(`TIOCSCTTY`) and execs the shell. Why not the others:
  - `pty.fork()` / `os.forkpty()` fork the Python process: the Python docs say that is unsafe on macOS when
    higher-level system APIs are in use, and since 3.12 it warns (DeprecationWarning) when other threads run,
    as they do in ComfyUI (the prompt worker). Under `-W error` that warning is an exception.
  - `subprocess.Popen` forks and execs in C (`_posixsubprocess`), runs no Python in the child and warns about
    nothing; `start_new_session` calls `setsid()` there. A new session has no controlling terminal and the
    slave, opened in the parent, does not become one: the helper's `ioctl(0, TIOCSCTTY)` makes it one. This is
    node-pty's macOS shape (posix_spawn with POSIX_SPAWN_SETSID, then a spawn-helper that takes the slave as
    controlling terminal and execs the shell).
  - `os.posix_spawn(setsid=True)` would do the same with the same helper, but has no `cwd` before Python 3.13
    (`posix_spawn_file_actions_addchdir_np`) and the pack runs on 3.10.
The helper runs on the server's own Python (`sys.executable -I -S`): nothing outside the standard library.

The master is read on the event loop (`loop.add_reader`), written there too, and a thread waits for the shell's
exit (`Popen.wait`), so no zombie is left and no SIGCHLD handler is taken from ComfyUI.
"""
import asyncio
import errno
import fcntl
import os
import pty
import signal
import struct
import subprocess
import sys
import termios
import threading
from collections.abc import Callable, Sequence

# The child side: fd 0 is the slave; it becomes the controlling terminal of the new session. Every signal goes back
# to its default and none stays blocked: an ignored disposition survives exec, and ComfyUI started in the
# background by a script (`comfyui &`, nohup) ignores SIGINT and SIGQUIT, which would leave Ctrl+C dead in every
# shell. Then the shell runs.
HELPER = ("import fcntl, os, signal, sys, termios\n"
          "for s in signal.valid_signals():\n"
          "    if s not in (signal.SIGKILL, signal.SIGSTOP):\n"
          "        try: signal.signal(s, signal.SIG_DFL)\n"
          "        except (OSError, ValueError): pass\n"
          "signal.pthread_sigmask(signal.SIG_SETMASK, [])\n"
          "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
          "os.execvp(sys.argv[1], sys.argv[1:])\n")

READ_SIZE = 65536
CLOSE_GRACE_SECONDS = 2.0


def set_size(fd: int, rows: int, cols: int) -> None:
    """Sets the terminal's size; on the master the kernel then sends SIGWINCH to the foreground process group."""
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class UnixPty:
    """One shell on its own pseudo-terminal, its own session and process group (its pid)."""

    def __init__(self, argv: Sequence[str], cwd: str, env: dict[str, str], rows: int, cols: int):
        if not sys.executable:
            raise RuntimeError("the server's Python has no sys.executable to run the terminal helper with")
        master, slave = pty.openpty()
        try:
            set_size(slave, rows, cols)
            self._proc = subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", HELPER, *argv],
                stdin=slave, stdout=slave, stderr=slave, cwd=cwd, env=env,
                start_new_session=True, close_fds=True,
            )
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        os.set_blocking(master, False)
        self._master = master
        self.pid = self._proc.pid
        self._loop: asyncio.AbstractEventLoop | None = None
        self._on_output: Callable[[bytes], None] | None = None
        self._on_exit: Callable[[int | None], None] | None = None
        self._reading = False
        self._eof = False
        self._outbox = bytearray()
        self._exited: asyncio.Future | None = None
        self.returncode: int | None = None

    def start(self, on_output: Callable[[bytes], None], on_exit: Callable[[int | None], None]) -> None:
        """Starts reading on the running loop; on_output gets the shell's bytes, on_exit its exit code, once."""
        self._loop = asyncio.get_running_loop()
        self._on_output, self._on_exit = on_output, on_exit
        self._exited = self._loop.create_future()
        self.resume()
        threading.Thread(target=self._wait, name=f"bcterminal-wait-{self.pid}", daemon=True).start()

    def _wait(self) -> None:
        code = self._proc.wait()
        loop = self._loop
        if loop is None:
            return
        try:
            loop.call_soon_threadsafe(self._exit, code)
        except RuntimeError:  # the loop is closed: ComfyUI is shutting down
            pass

    def _read(self) -> bool:
        """Reads what the master holds now and hands it on; False when nothing more can come (EIO on Linux once
        every slave is closed, 0 bytes on macOS) or nothing is there now."""
        try:
            data = os.read(self._master, READ_SIZE)
        except BlockingIOError:
            return False
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            data = b""
        if not data:
            self._eof = True
            self.pause()
            return False
        if self._on_output is not None:
            self._on_output(data)
        return True

    def _readable(self) -> None:
        self._read()

    def _exit(self, code: int) -> None:
        if self.returncode is not None:
            return
        # What the shell wrote last is still in the master: read it before the end is reported.
        # Bounded: a background job that outlived the shell may keep writing.
        for _ in range(64):
            if self._eof or self._master < 0 or not self._read():
                break
        self.pause()
        self._stop_writing()
        self.returncode = code
        if self._exited is not None and not self._exited.done():
            self._exited.set_result(code)
        if self._on_exit is not None:
            self._on_exit(code)

    def pause(self) -> None:
        """Stops reading the master; the shell blocks once the kernel's buffer is full."""
        if self._reading and self._loop is not None:
            self._loop.remove_reader(self._master)
            self._reading = False

    def resume(self) -> None:
        if not self._reading and not self._eof and self.returncode is None and self._loop is not None:
            self._loop.add_reader(self._master, self._readable)
            self._reading = True

    def write(self, data: bytes) -> None:
        """Queues keystrokes for the shell; what the master does not take now is written when it can."""
        if self.returncode is not None or self._loop is None:
            return
        waiting = bool(self._outbox)
        self._outbox += data
        if not waiting:
            self._flush()

    def _flush(self) -> None:
        try:
            written = os.write(self._master, self._outbox)
        except BlockingIOError:
            written = 0
        except OSError:
            self._outbox.clear()
            self._stop_writing()
            return
        del self._outbox[:written]
        if self._outbox and self._loop is not None:
            self._loop.add_writer(self._master, self._flush)
        else:
            self._stop_writing()

    def _stop_writing(self) -> None:
        if self._loop is not None and self._master >= 0:
            self._loop.remove_writer(self._master)

    def resize(self, rows: int, cols: int) -> None:
        if self.returncode is None:
            set_size(self._master, rows, cols)

    def _signal_group(self, sig: int) -> None:
        try:
            os.killpg(self.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    async def close(self) -> None:
        """Ends the shell and its process group: SIGHUP (and SIGCONT, so a stopped job sees it), SIGKILL after
        a grace period; waits for the exit, so no zombie is left; then closes the master."""
        if self.returncode is None:
            self._signal_group(signal.SIGHUP)
            self._signal_group(signal.SIGCONT)
            if self._exited is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(self._exited), CLOSE_GRACE_SECONDS)
                except asyncio.TimeoutError:
                    self._signal_group(signal.SIGKILL)
                    await self._exited
            else:
                self.kill_now()
        self._signal_group(signal.SIGKILL)  # what is left of the group (a job that ignored SIGHUP)
        self._close_master()

    def kill_now(self) -> None:
        """Ends the process group at once, without the loop (atexit): SIGKILL, then reaps the shell."""
        self._signal_group(signal.SIGKILL)
        try:
            self._proc.wait(timeout=CLOSE_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        self._close_master()

    def _close_master(self) -> None:
        if self._master < 0:
            return
        self.pause()
        self._stop_writing()
        os.close(self._master)
        self._master = -1
