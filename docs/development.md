# Development

The repository layout and its rules are in [CLAUDE.md](../CLAUDE.md), the one place they are kept.

## Environment

The checks run in the node pack development container of
[ComfyUI-Docker](https://github.com/0xBeycan/ComfyUI-Docker) (`dev/`, its README's "Developing node packs"): it
mounts the folder that holds this repo at `/work` and loads the pack into its ComfyUI. Open a shell in it, from
ComfyUI-Docker's `dev/`:

```
docker compose exec -w /work/ComfyUI-BCTerminal comfyui bash
```

The container's Python is ComfyUI's 3.14, with pytest and pytest-testmon; its caches stay in its cache volume, so
nothing is written into the repo. The pack itself runs on the Python of the ComfyUI it is installed in, 3.10 or
later. CI builds its own environment with uv from `pyproject.toml` and `uv.lock` (`uv sync --locked`).

## Checks

From the repo root, inside the container:

```
uv tool run ruff check .                                       # lint
uv tool run ty@1.2.0 check                                     # typecheck, against requires-python (3.10)
TESTMON_DATAFILE=/cache/testmon/comfyui-bcterminal \
  python -m pytest tests --testmon -q -rs                      # the tests a change affects; a skip is a failure
python -m pytest tests -q -rs                                  # every test, as CI runs them
node --test "tests/web/*.test.mjs"                             # the frontend's logic (Node 22+, no package)
uv audit --locked --preview-features audit-command             # known vulnerabilities in uv.lock (needs the network)
```

CI also audits `uv.lock` for macOS and Windows (`pywinpty` is Windows-only) and sends `vendor/audit.json`, the
vendored xterm.js versions, to OSV.

The PTY tests start real shells: bash on Linux and macOS (`tests/test_lib_pty_unix.py`), cmd.exe and
PowerShell on Windows (`tests/test_lib_pty_windows.py`, run by CI's Windows job). Each backend's file is left out
of collection on the other platform rather than skipped, since a skip fails CI. The route tests
(`tests/test_node_terminal.py`) serve the routes the way ComfyUI does, as registered and under `/api`, and use the
server's own Python as an interactive shell, so they run the same on every platform.

## Trying it in ComfyUI

Not part of the gate. Link or clone the repo into `ComfyUI/custom_nodes/`, start ComfyUI on a loopback address
(the default), open the bottom panel and its Terminal tab: no password. With `BCTERMINAL_ALLOW_REMOTE=1` and
`BCTERMINAL_PASSWORD` unset, the password is in `ComfyUI/user/__bcterminal/password`. To try the proxy mode, run
ComfyUI on another loopback port with `BCTERMINAL_PROXY_AUTH=1` behind any reverse proxy on the same machine; a
proxy that rewrites the Host needs the page's name in `BCTERMINAL_ALLOWED_HOSTS`. In a sandbox whose browser
goes through an HTTP proxy, open the page as `localhost`: Chromium sends a WebSocket to any other name through
that proxy.

## Vendored xterm.js

`vendor/` holds files from the npm tarballs `@xterm/xterm` 6.0.0 and `@xterm/addon-fit` 0.11.0, unchanged: the
`.mjs` builds, `xterm.css` and the licences. To move to another version, download the tarballs from
registry.npmjs.org, check each against the registry's `dist.integrity` (sha512), copy the same files, and update
the SHA-256 list and the versions in `tests/test_package.py`, `vendor/audit.json` and README.md.

pytest's config is `[tool.pytest]` in `pyproject.toml`, so the repo root is its rootdir and pytest-testmon traces the
pack's modules. The repo root is itself a package: `tests/conftest.py` collects it as a plain directory and binds it
as `bcterminal`, the way ComfyUI loads it.
