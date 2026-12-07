"""The running shells: a registry of sessions, each a shell on its own PTY.

A shell outlives its WebSocket. One socket (a `Sink`) is attached at a time and only it gets the output, never a
broadcast; a new attach closes the one before. The recent output is kept (bounded) and replayed on attach, so a
reloaded page sees it. While the socket's sender lags, reading the shell pauses (the shell then blocks on its
own writes) instead of the output piling up in memory.
"""
import asyncio
import contextlib
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from .pty import Pty

MAX_SIZE = 1000  # rows or columns: more than any screen shows
HIGH_WATER = 256 * 1024  # bytes queued for the socket at which reading pauses
LOW_WATER = 64 * 1024  # and below which it resumes
CHUNK = 64 * 1024  # bytes per socket frame
CLOSE_REPLACED = 4001  # WebSocket close code: another page attached to the shell


class LimitError(RuntimeError):
    """The cap on running shells is reached."""


class Sink(Protocol):
    """Where one shell's output goes: the attached WebSocket."""

    async def send_output(self, data: bytes) -> None: ...

    async def send_exit(self, code: int | None) -> None: ...

    async def close(self, code: int, reason: str) -> None: ...


@dataclass(frozen=True)
class ShellCommand:
    """What every new shell runs, all of it from the server's settings, never from a request."""

    argv: tuple[str, ...]
    cwd: str
    env: dict[str, str]


Spawner = Callable[[Sequence[str], str, dict[str, str], int, int], Pty]


def check_size(rows, cols) -> tuple[int, int]:
    """Validates a terminal size from a request; raises ValueError naming the accepted range."""
    if not all(type(v) is int and 1 <= v <= MAX_SIZE for v in (rows, cols)):
        raise ValueError(f"rows and cols must be whole numbers from 1 to {MAX_SIZE}")
    return rows, cols


class Session:
    """One shell, its recent output and its attached socket."""

    def __init__(self, session_id: str, number: int, pty: Pty, replay_bytes: int,
                 on_exit: Callable[["Session"], None]):
        self.id = session_id
        self.number = number
        self.pty = pty
        self.exit_code: int | None = None
        self.exited = False
        self._replay = bytearray()
        self._replay_bytes = replay_bytes
        self._on_exit = on_exit
        self._sink: Sink | None = None
        self._outbox = bytearray()
        self._wake = asyncio.Event()
        self._writer: asyncio.Task | None = None
        self._paused = False

    def start(self) -> None:
        self.pty.start(self._output, self._exit)

    @property
    def replay(self) -> bytes:
        return bytes(self._replay)

    def _remember(self, data: bytes) -> None:
        limit = self._replay_bytes
        if limit <= 0:
            return
        self._replay += data
        excess = len(self._replay) - limit
        if excess > 0:
            # Cut at a line start when one is near, so the replay rarely opens inside an escape sequence.
            newline = self._replay.find(b"\n", excess, excess + 4096)
            del self._replay[:newline + 1 if newline >= 0 else excess]

    def _output(self, data: bytes) -> None:
        self._remember(data)
        if self._sink is None:
            return
        self._outbox += data
        self._wake.set()
        if len(self._outbox) >= HIGH_WATER and not self._paused:
            self._paused = True
            self.pty.pause()

    def _exit(self, code: int | None) -> None:
        self.exited = True
        self.exit_code = code
        self._wake.set()
        self._on_exit(self)

    async def attach(self, sink: Sink) -> None:
        """Makes sink the one receiver: the socket attached before is closed, the recent output replayed."""
        old = self._sink
        if old is not None:
            await self.detach(old)
            await old.close(CLOSE_REPLACED, "attached elsewhere")
        self._sink = sink
        self._outbox = bytearray(self._replay)
        self._wake.set()
        self._writer = asyncio.get_running_loop().create_task(self._write(sink))

    async def detach(self, sink: Sink) -> None:
        """Stops sending to sink, if it is still the attached one; the shell runs on."""
        if self._sink is not sink:
            return
        self._sink = None
        self._outbox = bytearray()
        writer, self._writer = self._writer, None
        if writer is not None and writer is not asyncio.current_task():
            writer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await writer
        self._resume()

    def _resume(self) -> None:
        if self._paused:
            self._paused = False
            self.pty.resume()

    async def _write(self, sink: Sink) -> None:
        """Sends the queued output to sink in order; after the shell's exit, the exit message, then closes."""
        try:
            while self._sink is sink:
                await self._wake.wait()
                self._wake.clear()
                while self._outbox and self._sink is sink:
                    chunk = bytes(self._outbox[:CHUNK])
                    del self._outbox[:CHUNK]
                    await sink.send_output(chunk)
                    if len(self._outbox) < LOW_WATER:
                        self._resume()
                if self.exited and self._sink is sink and not self._outbox:
                    await sink.send_exit(self.exit_code)
                    self._sink = None
                    await sink.close(1000, "the shell exited")
                    return
        except asyncio.CancelledError:
            raise
        except (OSError, RuntimeError):  # the socket broke: the page reconnects and gets the replay
            if self._sink is sink:
                self._sink = None
                self._outbox = bytearray()
                self._resume()

    def write(self, data: bytes) -> None:
        self.pty.write(data)

    def resize(self, rows: int, cols: int) -> None:
        self.pty.resize(*check_size(rows, cols))

    async def close(self) -> None:
        """Ends the shell; the attached socket, if any, is told the exit and closed."""
        await self.pty.close()
        sink = self._sink
        if sink is not None and not self.exited:
            await self.detach(sink)
            await sink.close(1000, "the shell was closed")


class Registry:
    """Every running shell, by a random id."""

    def __init__(self, command: ShellCommand, spawner: Spawner, max_shells: int, replay_bytes: int):
        self._command = command
        self._spawn = spawner
        self._max = max_shells
        self._replay_bytes = replay_bytes
        self._sessions: dict[str, Session] = {}
        self._closing: set[asyncio.Task] = set()

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def list(self) -> list[dict]:
        return [{"id": s.id, "number": s.number} for s in self._sessions.values()]

    def create(self, rows: int, cols: int) -> Session:
        """Starts a new shell of the given size; raises LimitError at the cap, ValueError for a bad size."""
        rows, cols = check_size(rows, cols)
        if len(self._sessions) >= self._max:
            raise LimitError(f"{self._max} shells are running, the most BCTERMINAL_MAX_SHELLS allows: close one")
        used = {s.number for s in self._sessions.values()}
        number = next(n for n in range(1, self._max + 2) if n not in used)
        session_id = secrets.token_urlsafe(16)
        command = self._command
        pty = self._spawn(command.argv, command.cwd, dict(command.env), rows, cols)
        session = Session(session_id, number, pty, self._replay_bytes, self._exited)
        self._sessions[session_id] = session
        session.start()
        return session

    def _exited(self, session: Session) -> None:
        """The shell ended by itself: it leaves the list; its PTY is closed once the loop is free."""
        self._sessions.pop(session.id, None)
        task = asyncio.get_running_loop().create_task(session.pty.close())
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    async def delete(self, session_id: str) -> bool:
        session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        await session.close()
        return True

    async def shutdown(self) -> None:
        """Ends every shell (ComfyUI's shutdown)."""
        sessions = list(self._sessions.values())
        self._sessions.clear()
        await asyncio.gather(*(s.close() for s in sessions), *self._closing, return_exceptions=True)

    def kill_now(self) -> None:
        """Ends every shell at once, without the loop (atexit, when the loop is gone)."""
        sessions = list(self._sessions.values())
        self._sessions.clear()
        for session in sessions:
            session.pty.kill_now()
