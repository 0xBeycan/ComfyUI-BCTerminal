"""The Unix PTY backend (libs/pty_unix.py) on a real bash: session and controlling terminal, Ctrl+C, job control,
resize, exit, close (no process of the group left, no zombie), and no fork warning while other threads run."""
import asyncio
import os
import shutil
import signal
import subprocess
import sys
import time

from bcterminal.libs.pty_unix import UnixPty

BASH = shutil.which("bash") or "/bin/bash"
ARGV = [BASH, "--norc", "--noprofile", "-i"]


class Shell:
    """A bash on a UnixPty, with its output collected."""

    def __init__(self, rows=24, cols=80):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TERM": "xterm-256color", "PS1": "$ ",
               "HOME": os.environ.get("HOME", "/")}
        self.pty = UnixPty(ARGV, os.getcwd(), env, rows, cols)
        self.output = bytearray()
        self.exited = asyncio.Event()
        self.pty.start(self.output.extend, lambda code: self.exited.set())

    async def expect(self, text: str, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while text.encode() not in self.output:
            if time.monotonic() > deadline:
                raise AssertionError(f"{text!r} not in {bytes(self.output)!r}")
            await asyncio.sleep(0.02)

    async def run(self, line: str, marker: str) -> None:
        self.pty.write(line.encode() + b"\n")
        await self.expect(marker)


def test_shell_leads_its_session_on_its_controlling_terminal():
    async def main():
        shell = Shell()
        assert os.getsid(shell.pty.pid) == shell.pty.pid
        assert os.getpgid(shell.pty.pid) == shell.pty.pid
        # /dev/tty opens only on a controlling terminal
        await shell.run("exec 3</dev/tty && echo CTTY-$((40+2))", "CTTY-42")
        await shell.pty.close()

    asyncio.run(main())


def test_ctrl_c_interrupts_and_the_shell_lives_on():
    async def main():
        shell = Shell()
        shell.pty.write(b"sleep 100\n")
        await asyncio.sleep(0.3)
        shell.pty.write(b"\x03")
        await shell.run("echo ALIVE-$((1+1))", "ALIVE-2")
        await shell.pty.close()

    asyncio.run(main())


def test_ctrl_c_works_when_the_server_ignores_sigint():
    # ComfyUI started in the background by a script (`&`, nohup) ignores SIGINT; an ignored signal survives exec.
    async def main():
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            shell = Shell()
        finally:
            signal.signal(signal.SIGINT, previous)
        shell.pty.write(b"sleep 100\n")
        await asyncio.sleep(0.3)
        shell.pty.write(b"\x03")
        await shell.run("echo BACK-$((2+2))", "BACK-4")
        await shell.pty.close()

    asyncio.run(main())


def test_job_control_background_fg_and_ctrl_z():
    async def main():
        shell = Shell()
        await shell.run("sleep 100 &", "[1]")
        shell.pty.write(b"fg\n")
        await asyncio.sleep(0.3)
        shell.pty.write(b"\x1a")  # Ctrl+Z
        await shell.expect("Stopped")
        await shell.run("jobs; echo JOBS-$((2+3))", "JOBS-5")
        assert b"sleep 100" in shell.output
        await shell.pty.close()

    asyncio.run(main())


def test_echo_round_trip_and_resize():
    async def main():
        shell = Shell(24, 80)
        await shell.run("echo RT-$((6*7)); stty size", "24 80")
        assert b"RT-42" in shell.output
        shell.pty.resize(30, 100)
        await shell.run("stty size", "30 100")
        await shell.pty.close()

    asyncio.run(main())


def test_exit_is_reported_with_its_code_after_the_last_output():
    async def main():
        shell = Shell()
        codes = []
        shell.pty._on_exit = codes.append
        shell.pty.write(b"echo LAST-$((9*9)); exit 3\n")
        await shell.expect("LAST-81")
        for _ in range(250):
            if codes:
                break
            await asyncio.sleep(0.02)
        assert codes == [3]
        await shell.pty.close()

    asyncio.run(main())


def test_close_leaves_no_process_of_the_group_and_no_zombie():
    async def main():
        shell = Shell()
        await shell.run("sleep 100 & echo STARTED-$((1+2))", "STARTED-3")
        shell.pty.write(b"trap '' HUP; sleep 101\n")  # a foreground job that ignores SIGHUP
        await asyncio.sleep(0.3)
        pid = shell.pty.pid
        await shell.pty.close()
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError("a process of the shell's group is still running")
        try:
            os.waitpid(pid, os.WNOHANG)  # noqa: ASYNC222 - WNOHANG: it does not wait
        except ChildProcessError:
            pass  # reaped: no zombie
        else:
            raise AssertionError("the shell was not reaped")

    asyncio.run(main())


def test_close_ends_a_shell_that_ignores_sighup():
    async def main():
        shell = Shell()
        await shell.run("trap '' HUP; echo TRAPPED-$((3+4))", "TRAPPED-7")
        started = time.monotonic()
        await shell.pty.close()
        assert time.monotonic() - started < 10
        assert shell.pty.returncode is not None

    asyncio.run(main())


def test_kill_now_works_without_the_loop():
    async def start():
        return Shell()

    shell = asyncio.run(start())
    pid = shell.pty.pid
    shell.pty.kill_now()
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return
    raise AssertionError("the group survived kill_now")


SPAWN_UNDER_WARNINGS = f"""
import asyncio, sys, threading, time
sys.path.insert(0, {os.path.dirname(os.path.dirname(os.path.abspath(__file__)))!r})
from libs.pty_unix import UnixPty
threading.Thread(target=time.sleep, args=(3,), daemon=True).start()
async def main():
    out = bytearray(); done = asyncio.Event()
    pty = UnixPty({ARGV!r}, "/", {{"PATH": "/usr/bin:/bin", "PS1": "$ "}}, 24, 80)
    pty.start(out.extend, lambda code: done.set())
    pty.write(b"exit 0\\n")
    await asyncio.wait_for(done.wait(), 10)
    await pty.close()
    print("OK")
asyncio.run(main())
"""


def test_no_deprecation_warning_with_another_thread_running():
    # A process of its own: -W error turns any warning (os.fork's with threads, since 3.12) into a failure.
    result = subprocess.run([sys.executable, "-W", "error", "-c", SPAWN_UNDER_WARNINGS], capture_output=True,
                            text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "OK"

