"""The Windows PTY backend (libs/pty_windows.py) on ConPTY with cmd.exe: echo round trip, resize, exit with the
output drained before it, close ending the process tree. Collected on Windows only (tests/conftest.py)."""
import asyncio
import os
import subprocess
import time

from bcterminal.libs.pty_windows import WindowsPty

CMD = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")


class Shell:
    def __init__(self, argv=(CMD,), rows=24, cols=80):
        self.pty = WindowsPty(list(argv), os.getcwd(), dict(os.environ), rows, cols)
        self.output = bytearray()
        self.codes = []
        self.pty.start(self.output.extend, self.codes.append)

    async def expect(self, text, timeout=15.0):
        deadline = time.monotonic() + timeout
        while text.encode() not in self.output:
            if time.monotonic() > deadline:
                raise AssertionError(f"{text!r} not in {bytes(self.output)!r}")
            await asyncio.sleep(0.05)

    async def run(self, line, marker):
        self.pty.write(line.encode() + b"\r\n")
        await self.expect(marker)


def alive(pid):
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False)
    return str(pid) in out.stdout


def children(pid):
    command = f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid}' | ForEach-Object ProcessId"
    out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], capture_output=True, text=True,
                         check=False)
    return [line for line in out.stdout.split() if line.isdigit()]


def test_echo_round_trip():
    async def main():
        shell = Shell()
        await shell.run("set /a 6*7", "42")
        await shell.pty.close()

    asyncio.run(main())


def test_resize():
    async def main():
        shell = Shell(argv=("powershell.exe", "-NoLogo", "-NoProfile"), rows=24, cols=80)
        await shell.run("'SIZE ' + $Host.UI.RawUI.WindowSize.Width", "SIZE 80")
        shell.pty.resize(30, 100)
        await asyncio.sleep(0.5)
        await shell.run("'SIZE ' + $Host.UI.RawUI.WindowSize.Width", "SIZE 100")
        await shell.pty.close()

    asyncio.run(main())


def test_exit_after_the_last_output():
    async def main():
        shell = Shell()
        shell.pty.write(b"echo LAST-OUTPUT & exit 3\r\n")
        for _ in range(300):
            if shell.codes:
                break
            await asyncio.sleep(0.05)
        assert shell.codes == [3]
        assert b"LAST-OUTPUT" in shell.output
        await shell.pty.close()

    asyncio.run(main())


def test_close_ends_the_process_tree():
    async def main():
        shell = Shell()
        await shell.run('start /b ping -n 100 127.0.0.1 >nul & echo STARTED', "STARTED")
        pid = shell.pty.pid
        await shell.pty.close()
        await asyncio.sleep(1)
        assert not await asyncio.to_thread(alive, pid)
        assert not await asyncio.to_thread(children, pid)

    asyncio.run(main())
