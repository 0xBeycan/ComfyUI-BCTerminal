"""The shell registry (libs/sessions.py) on a fake PTY: one receiver at a time, replay order and bound, the cap,
backpressure, exit, delete and shutdown."""
import asyncio

import pytest
from bcterminal.libs.sessions import (
    CLOSE_REPLACED,
    HIGH_WATER,
    LimitError,
    Registry,
    ShellCommand,
    check_size,
)


class FakePty:
    def __init__(self, argv, cwd, env, rows, cols):
        self.argv, self.cwd, self.env, self.size = tuple(argv), cwd, env, (rows, cols)
        self.pid = 4242
        self.returncode = None
        self.written = bytearray()
        self.paused = False
        self.closed = False
        self.killed = False

    def start(self, on_output, on_exit):
        self.output, self.exit = on_output, on_exit

    def write(self, data):
        self.written += data

    def resize(self, rows, cols):
        self.size = (rows, cols)

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    async def close(self):
        self.closed = True

    def kill_now(self):
        self.killed = True


class FakeSink:
    def __init__(self, delay=0.0):
        self.data = bytearray()
        self.exits = []
        self.closed = None
        self.delay = delay

    async def send_output(self, data):
        if self.delay:
            await asyncio.sleep(self.delay)
        self.data += data

    async def send_exit(self, code):
        self.exits.append(code)

    async def close(self, code, reason):
        self.closed = code


COMMAND = ShellCommand(argv=("/bin/server-shell", "-l"), cwd="/srv", env={"TERM": "xterm-256color"})


def registry(max_shells=10, replay=1024):
    return Registry(COMMAND, FakePty, max_shells, replay)


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


def test_create_runs_the_configured_shell_and_lists_it():
    async def main():
        shells = registry()
        session = shells.create(30, 100)
        assert session.pty.argv == ("/bin/server-shell", "-l")
        assert session.pty.cwd == "/srv" and session.pty.size == (30, 100)
        assert shells.list() == [{"id": session.id, "number": 1}]
        assert len(session.id) >= 20  # random, not guessable

    asyncio.run(main())


def test_the_cap_holds_and_numbers_are_reused():
    async def main():
        shells = registry(max_shells=2)
        first = shells.create(24, 80)
        shells.create(24, 80)
        with pytest.raises(LimitError):
            shells.create(24, 80)
        await shells.delete(first.id)
        assert shells.create(24, 80).number == 1

    asyncio.run(main())


def test_bad_sizes_are_refused():
    for rows, cols in [(0, 80), (24, 1001), ("24", 80), (24.0, 80), (None, 80), (True, 80)]:
        with pytest.raises(ValueError):
            check_size(rows, cols)
    assert check_size(1, 1000) == (1, 1000)


def test_two_sockets_never_both_receive():
    async def main():
        session = registry().create(24, 80)
        first, second = FakeSink(), FakeSink()
        await session.attach(first)
        session.pty.output(b"one ")
        await settle()
        await session.attach(second)
        assert first.closed == CLOSE_REPLACED
        session.pty.output(b"two")
        await settle()
        assert bytes(first.data) == b"one "
        assert bytes(second.data) == b"one two"  # the replay, then the live output

    asyncio.run(main())


def test_replay_keeps_order_and_its_bound():
    async def main():
        session = registry(replay=100).create(24, 80)
        for i in range(50):
            session.pty.output(f"{i:03d}\n".encode())
        replay = session.replay
        assert len(replay) <= 100
        assert replay.endswith(b"049\n") and replay.startswith(b"0")
        numbers = [int(line) for line in replay.split()]
        assert numbers == sorted(numbers) and numbers == list(range(numbers[0], 50))
        sink = FakeSink()
        await session.attach(sink)
        await settle()
        assert bytes(sink.data) == replay

    asyncio.run(main())


def test_no_replay_when_set_to_zero():
    async def main():
        session = registry(replay=0).create(24, 80)
        session.pty.output(b"lost")
        sink = FakeSink()
        await session.attach(sink)
        await settle()
        assert sink.data == b""

    asyncio.run(main())


def test_reading_pauses_while_the_socket_lags():
    async def main():
        session = registry(replay=0).create(24, 80)
        sink = FakeSink(delay=0.01)
        await session.attach(sink)
        session.pty.output(b"x" * (HIGH_WATER + 1))
        assert session.pty.paused
        for _ in range(200):
            if not session.pty.paused:
                break
            await asyncio.sleep(0.01)
        assert not session.pty.paused
        for _ in range(200):
            if len(sink.data) == HIGH_WATER + 1:
                break
            await asyncio.sleep(0.01)
        assert len(sink.data) == HIGH_WATER + 1

    asyncio.run(main())


def test_detach_resumes_reading_and_the_shell_runs_on():
    async def main():
        shells = registry(replay=0)
        session = shells.create(24, 80)
        sink = FakeSink(delay=1)
        await session.attach(sink)
        session.pty.output(b"x" * (HIGH_WATER + 1))
        assert session.pty.paused
        await session.detach(sink)
        assert not session.pty.paused
        assert shells.get(session.id) is session

    asyncio.run(main())


def test_exit_sends_the_rest_then_the_exit_and_leaves_the_list():
    async def main():
        shells = registry()
        session = shells.create(24, 80)
        sink = FakeSink()
        await session.attach(sink)
        session.pty.output(b"bye")
        session.pty.exit(0)
        await settle()
        assert bytes(sink.data) == b"bye" and sink.exits == [0] and sink.closed == 1000
        assert shells.list() == [] and session.pty.closed

    asyncio.run(main())


def test_input_and_resize_reach_the_pty():
    async def main():
        session = registry().create(24, 80)
        session.write(b"ls\r")
        session.resize(40, 120)
        assert session.pty.written == b"ls\r" and session.pty.size == (40, 120)
        with pytest.raises(ValueError):
            session.resize(0, 0)

    asyncio.run(main())


def test_delete_and_shutdown_leave_no_shell():
    async def main():
        shells = registry()
        a, b, c = (shells.create(24, 80) for _ in range(3))
        sink = FakeSink()
        await a.attach(sink)
        assert await shells.delete(a.id)
        assert a.pty.closed and sink.closed == 1000
        assert not await shells.delete(a.id)
        await shells.shutdown()
        assert b.pty.closed and c.pty.closed and shells.list() == []

    asyncio.run(main())


def test_kill_now_ends_every_shell():
    async def main():
        shells = registry()
        sessions = [shells.create(24, 80) for _ in range(2)]
        shells.kill_now()
        assert all(s.pty.killed for s in sessions) and shells.list() == []

    asyncio.run(main())
