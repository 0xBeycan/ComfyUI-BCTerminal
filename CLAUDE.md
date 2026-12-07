# ComfyUI-BCTerminal

A ComfyUI extension pack with no nodes: a terminal in the ComfyUI web frontend's bottom panel, next to Logs, like
VS Code's (a tab per shell, `+` opens one, `x` ends it), in any install of ComfyUI 0.47.0 or later on Linux, macOS
and Windows, safe by default. The backend runs inside ComfyUI's own aiohttp server (PromptServer routes); the frontend is plain
JavaScript in `web/js/`. `README.md` is the user's page, `docs/development.md` the developer's.

## Development and test environment

- Development and tests run in the node pack development container of 0xBeycan/ComfyUI-Docker (`dev/`, built
  on `beycanai/comfyui:mac-*`): it mounts this repo at `/work/ComfyUI-BCTerminal` and loads it into its ComfyUI.
  The gate runs there on ComfyUI's Python 3.14 (`/opt/venv`, which carries pytest and pytest-testmon); ruff and
  ty run through `uv tool run`. Nothing is installed or cached in the repo folder: no `.venv`, and the bytecode,
  lint and testmon files live in the container's cache volume. pip is not used.
- CI builds its own environment with uv from `pyproject.toml` and `uv.lock` (`uv sync --locked`, pytest in the
  `dev` group; `.python-version` holds `3.14`). A dependency is added in the container with `uv add --no-sync`
  (a test-only one with `--dev`), which makes no `.venv`; a runtime one also goes into `requirements.txt`, which
  ComfyUI-Manager and git installs read and the container installs at start.
- The pack itself runs on the Python of the user's ComfyUI: `requires-python` is ComfyUI's floor (`>=3.10`), so
  the pack's code uses no syntax or standard-library API newer than 3.10. ruff takes its target version from
  `requires-python`.
- The target ComfyUI version is v0.47.0: `[tool.comfy] requires-comfyui = ">=0.47.0"`. Facts about ComfyUI
  and any check against it use this version; nothing older is promised. Raising it is its own change.
- Node: pnpm, never npm or yarn, if a JavaScript tool is ever needed. The frontend needs none: ComfyUI serves
  `web/` as it is, nothing is built. Third-party JavaScript is vendored as files, at pinned versions, with their
  checksums and licences.
- Everything in the repo is English: code, identifiers, comments, commit messages, logs, error strings.
- Every test is light and needs no network and no GPU. The same suite runs in the development container and in
  CI (`.github/workflows/tests.yml`).

## Tests and gates

The gate of a change: lint, typecheck and the tests the change affects, run from the repo root inside the
development container (`docker compose exec -w /work/ComfyUI-BCTerminal comfyui bash`, from ComfyUI-Docker's
`dev/`). A change is done only when these pass.

```
uv tool run ruff check .
uv tool run ty@1.2.0 check
TESTMON_DATAFILE=/cache/testmon/comfyui-bcterminal python -m pytest tests --testmon -q -rs   # affected tests only; a skip is red
```

ty is pinned to an exact version, raised as its own change; it takes the Python version from
`requires-python`, so it also holds the code to 3.10. pytest-testmon records which code each test runs in
`TESTMON_DATAFILE` (the container's cache volume, one file per pack) and selects only the tests a change reaches;
its first run, and a run without that file, runs them all. The full suite (`python -m pytest tests -q -rs`) runs
in CI on every pull request to `main` and before a release.

pytest's config is `[tool.pytest]` in `pyproject.toml`, so the repo root is its rootdir and pytest-testmon traces the
pack's modules, not only `tests/`. The repo root is itself a package: `tests/conftest.py` collects it as a plain
directory and binds the root `__init__.py` as the package `bcterminal`, the way ComfyUI loads it. Tests import pack code as
`bcterminal.<module>`.

Demonstration runs (ComfyUI started with the pack, the panel opened in a browser) are not part of the gate and
run only when the owner asks.

## Layout

- The root `__init__.py` only registers: `NODE_CLASS_MAPPINGS` and `NODE_DISPLAY_NAME_MAPPINGS` stay empty (no
  nodes), `WEB_DIRECTORY = "./web"`, and the HTTP routes through a `register_routes()` that returns at once
  outside a running server.
- Two layers, one-way (`nodes -> libs`), as in ComfyUI-BCNodes:
  - `nodes/`: the ComfyUI surface: the PromptServer routes, the WebSocket handler, the startup and shutdown
    hooks. The only layer that imports `server`, `aiohttp`, `comfy.*` or `folder_paths`.
  - `libs/`: the rest, ComfyUI-free: the PTY backends, the shell sessions, the security rules. Standard library
    only (and pywinpty on Windows), so it is tested without ComfyUI.
- Every import inside the pack is relative. At module level only the standard library and pack modules;
  `nodes/` may import `server` and `aiohttp` at module level inside a guarded `try` (ComfyUI has loaded both).
  Importing the pack starts no shell.
- `web/js/`: the frontend. ComfyUI imports every `.js` file under `web/` as an extension, so a vendored library
  is never a `.js` file there. `terminal.js` is the panel; `terminal_core.js` its DOM-free logic (tested under Node).
- `vendor/`: xterm.js and its fit addon, unchanged from npm, outside `web/` and served only by the pack's own
  route (`/bcterminal/vendor/{name}`, an allowlist with explicit MIME types: `.mjs` has no MIME type in
  Python 3.10's `mimetypes` nor reliably on Windows). `tests/test_package.py` holds their SHA-256.
- `tests/`: flat, each basename carrying its layer (`test_lib_*.py`, `test_node_*.py`); never a `tests/nodes/`,
  which pytest would make an importable top-level `nodes`, ComfyUI's own module name. Frontend tests are
  `tests/web/*.test.mjs`, run with `node --test` (Node 22+, no package).

## Coding style

- Before writing new code, search the pack for code that already does the same work (grep for the operation, not
  only the name). If it exists, call it. Never write a second copy.
- Small functions with one job; explicit data contracts (a dataclass inside, a TypedDict for a message that goes
  over the wire); errors that say what to do; no silent defaults.
- A new function exists only when identical code already lives in 2+ places (reduce it to one) or future code of
  this pack is likely (~70-80%) to reuse it. Otherwise the code stays inline.
- A value that can differ between installs is a setting (an environment variable read at startup), not a
  constant.

## Untrusted input

Every route is reachable by any client that reaches ComfyUI, and a saved workflow is a file from a stranger, so
every request field, query value, header and frontend setting is untrusted. These hold for all code, before and
after the security model of the steps below:

- A value that reaches the file system is resolved with `os.path.realpath` and must stay, by `os.path.commonpath`,
  inside the one folder it may use, links followed, before anything is read, written, renamed, deleted or
  listed. A folder outside comes only from a setting the machine's owner sets at startup (an environment
  variable), never from a request.
- Nothing a request supplies is run, imported or handed to a shell as a command: requests carry ids, keystrokes
  for an attached, authenticated shell, and sizes; the shell and its arguments come from the server's settings.
- Secrets stay on the server and no route returns them; a check compares in constant time.
- Reads count as much as writes. A fix for one finding sweeps the whole pack for every place of the same kind.

## Git

- The owner's global rules (user-level Claude configuration) apply: work and commit on the checked-out branch, no
  new branches or worktrees unless the owner asks, push after each verified commit (`main` tracks `origin`),
  publish only when the owner says so.
- Work happens on `main` until the owner calls a version the first release. Then `alpha` opens from `main` and
  work moves there; `main` takes `alpha` only through a pull request, only when the owner says so, and only once
  the PR's `Tests` check has passed. A release is cut from `main`.
- `.github/workflows/tests.yml` runs every gate of "Tests and gates" on each pull request to `main` and on
  demand.
  `.github/workflows/publish.yml` publishes to the Comfy Registry when a GitHub Release is published, as in
  ComfyUI-BCNodes and ComfyUI-BCVideoNodes, or when started by hand (`workflow_dispatch`).

## Licences

- The code is MIT (`LICENSE`). Vendored third-party code keeps its licence file next to it, and the README's
  Licence section names it.

## Start here (temporary: delete this section once its last step is done)

Work starts on the owner's go, at the first step below not marked done. Each step follows the global rules: its
plan in chat first, then the owner's go. A step is marked done here, in the same commit, once its check passes.

### What we build

A bottom-panel tab "Terminal" next to Logs: VS Code-like tabs, one shell per tab, `+` new, `x` close (ends the
shell); Ctrl+C and job control work; the terminal follows the panel's size; a closed or reloaded page reconnects
to its shells and sees their recent output; ComfyUI's shortcuts do not take the keys while the terminal has
focus. It works in any install of ComfyUI 0.47.0 or later (Linux, macOS, Windows), depends on nothing outside the pack, and is safe
by default. The security model is the pack's main selling point. The setting names below (`BCTERMINAL_*`) and
the route paths are proposals until the owner confirms them in their step.

### Facts behind the plan (checked 2026-12-05)

- ComfyUI's own Terminal tab is Desktop-only: https://docs.comfy.org/interface/bottom-panel ("a Terminal on the
  Desktop app only"). Comfy-Org/Comfy-Desktop PR #1365 (merged 2026-08-02) took terminal access away from hosted
  ComfyUI and moved Desktop's terminal into popouts: https://github.com/Comfy-Org/Comfy-Desktop/pull/1365
- The closest existing pack, https://github.com/jekverse/terminal-comfyui, runs one global shell, sends its
  output to every client (`PromptServer.send_sync` without a client id), has no auth, and takes a `command` field
  from `POST /terminal/execute`.
- Exec-capable packs on the Comfy Registry: comfy-pilot and comfyui-rb-command were Banned, then Flagged; both
  latest versions are `NodeVersionStatusFlagged` (https://api.comfy.org/nodes/comfy-pilot,
  https://api.comfy.org/nodes/comfyui-rb-command). The id `comfyui-bcterminal` is free (404 there).
- ComfyUI-Manager's README, "How to register your custom node into ComfyUI-Manager", still asks for an entry in
  `custom-node-list.json` through a pull request: https://github.com/Comfy-Org/ComfyUI-Manager
- Bottom panel tabs: `app.registerExtension({ bottomPanelTabs: [{ id, title, type: "custom", render(el) }] })`,
  https://docs.comfy.org/custom-nodes/js/javascript_bottom_panel_tabs
- ComfyUI v0.47.0 (`comfy/cli_args.py`): `--listen` defaults to `127.0.0.1`, takes a comma-separated list, and
  bare `--listen` means `0.0.0.0,::`. `requires-python = ">=3.10"`.
- ComfyUI `server.py`: its origin check (`create_origin_only_middleware`) acts only when the Host is a loopback
  address, and `--enable-cors-header` replaces it with a CORS middleware. `GET /extensions` lists every
  `**/*.js` under each `WEB_DIRECTORY`, and the frontend imports each one.
- ComfyUI `server.py`, `add_routes`: every PromptServer route is served twice, as registered and under `/api`
  (`"/api" + route.path`). The frontend's `api.apiURL(route)` and `api.fetchApi` build `api_base + "/api" +
  route` (Comfy-Org/ComfyUI_frontend, `packages/api-client/src/ComfyApi.ts`), and `api_base` is a subpath when
  ComfyUI sits behind a reverse proxy at one.
- ComfyUI `app/logger.py` wraps `sys.stdout` and `sys.stderr` (`LogInterceptor`), keeps the lines and serves them
  at `/internal/logs` (the Logs tab). `folder_paths.get_system_user_directory(name)` gives `user/__<name>`,
  "only accessible via internal API, not through HTTP endpoints".
- Python 3.14 docs, `os.forkpty()` (and `pty.fork()`, which uses it): "On macOS the use of this function is
  unsafe when mixed with using higher-level system APIs"; since 3.12 it raises a DeprecationWarning when it
  detects other threads. ComfyUI's process has threads (the prompt worker).
- microsoft/node-pty (VS Code's PTY): `forkpty(3)` on Linux; on macOS `posix_spawn` with `POSIX_SPAWN_SETSID`
  and a `spawn-helper` that opens the slave without `O_NOCTTY` (which makes it the controlling terminal) and
  `execvp`s the shell (`src/unix/pty.cc`, `src/unix/spawn-helper.cc`).
- pywinpty 3.1.2 (PyPI, Python >=3.10): ConPTY, which needs Windows 10 1809 or later.
- npm: `@xterm/xterm` 6.0.0 ships `lib/xterm.mjs`; `@xterm/addon-fit` 0.11.0 ships `lib/addon-fit.mjs`.

### Steps

0. **Skeleton** (done): this repo, the checks, CI, the publish workflow (manual only).

Steps 1 to 8 were done together on the owner's go of 2026-12-07 ("do everything, I test locally at the end").
The decisions they asked of the owner were taken with the recommended option and are recorded in each step;
the owner can reverse any of them.

1. **Unix spawn method, decided with evidence.** Candidates: (a) `pty.fork()` / `os.forkpty()`, as ptyprocess
   and Jupyter's terminado do, against the 3.14 warnings above; (b) `subprocess.Popen` (fork and exec in C) on
   the slave of `pty.openpty()` with `start_new_session=True`, through a small standard-library helper that takes
   the slave as its controlling terminal and execs the shell (node-pty's macOS shape); (c) `os.posix_spawn` with
   `setsid=True` and the same helper. Write the choice and its sources into this step.
   **Done: (b).** `subprocess.Popen` forks and execs in C and warns about nothing; a helper on the server's own
   Python (`-I -S`) resets every signal to its default (an ignored SIGINT survives exec: ComfyUI started with `&`
   or nohup ignores it, which left Ctrl+C dead, found in the live run), takes the slave as controlling terminal
   (`TIOCSCTTY`) and execs the shell. (a) warns since 3.12 with threads and is unsafe on macOS (Python docs);
   (c) has no `cwd` before 3.13. Sources: Python 3.14 `os.forkpty` docs, node-pty `src/unix/pty.cc` and
   `spawn-helper.cc`. macOS runs on a CI runner (`macos-latest`), no host exception; CI runs on the pull
   request, no `push` trigger.
   Files: `libs/pty_unix.py` (spawn only), `tests/test_lib_pty_unix.py`.
   Verified by tests on Linux and macOS: the shell leads its own session and the PTY is its controlling terminal;
   `\x03` interrupts `sleep 100` and the shell lives on; `sleep 100 &`, `fg`, Ctrl+Z work; no DeprecationWarning
   under `-W error` with a second thread running. Linux runs in the development container. macOS cannot run
   there: whether its tests run on a CI macOS runner (spending, step 2) or on the Mac as a host exception the
   owner approves is decided here. CI fires on a pull request to `main` or by hand, while work happens on `main`
   without pull requests, so a CI result needs `gh workflow run tests.yml` after the push, unless the owner adds
   a `push: branches: [main]` trigger (decided here).

2. **Unix PTY backend.** Non-blocking reads on the event loop (`loop.add_reader`), writes, resize (`TIOCSWINSZ`
   on the master; the kernel sends SIGWINCH), exit detection, close (SIGHUP to the process group, SIGKILL after a
   grace period, `waitpid`: no zombie). The shell comes from the server side only: `BCTERMINAL_SHELL`, else
   `$SHELL`, else the login shell from `pwd`, else `/bin/sh`; `TERM=xterm-256color`; cwd ComfyUI's base
   directory. Add `tests/test_layers.py` (ComfyUI imports only in `nodes/`, `libs/` never imports `nodes/`, every
   pack import relative) and a CI matrix: ubuntu and macos, Python 3.14 and 3.10. The matrix is the owner's
   spending decision, put to the owner here: on a private repo every minute counts against the account's Actions
   quota at its runner's rate (per minute: Linux $0.006, Windows $0.010, macOS $0.062;
   https://docs.github.com/en/billing/reference/actions-runner-pricing, 2026-12-05); where macOS runs is
   step 1's decision.
   **Done.** Matrix: ubuntu 3.10 and 3.14, macOS 3.14, Windows 3.14 (the repo is private: macOS minutes count
   10x; drop the macOS row to save them).
   Files: `libs/pty_unix.py`, `tests/test_lib_pty_unix.py`, `tests/test_layers.py`, `.github/workflows/tests.yml`.
   Verified by: an echo round trip; `stty size` reports a resize; after close no process of the group is left
   (`os.killpg(pgid, 0)` raises `ProcessLookupError`) and no zombie. Linux in the development container;
   macOS and CI as in step 1.

3. **Windows PTY backend** through pywinpty (ConPTY, Windows 10 1809+): reads on a thread, handed to the loop with
   `call_soon_threadsafe`; resize; output drained before close; the process tree ended. Shell:
   `BCTERMINAL_SHELL`, else PowerShell (`pwsh` when on PATH, else `powershell.exe`), as VS Code. pywinpty becomes
   the one runtime dependency, Windows only (**done**; pywinpty's low-level `PTY` is used, not `PtyProcess`,
   which relays output through a TCP socket on 127.0.0.1): `pywinpty; sys_platform == "win32"` in `pyproject.toml` and
   `requirements.txt`. CI matrix gains windows.
   Files: `libs/pty_windows.py`, `tests/test_lib_pty_windows.py`, `pyproject.toml`, `requirements.txt`,
   `uv.lock`, the workflow.
   Verified by: step 2's tests on windows-latest in CI, run as in step 1 (`gh workflow run tests.yml` after the
   push); the Windows minutes are part of step 2's spending decision. The Mac cannot run
   them: say so in the report.

4. **Shell sessions** (done). A registry of shells: a random id each; create (with a cap, e.g. 10), list, delete (ends
   the shell). A shell outlives its WebSocket; one WebSocket is attached at a time and only it gets the output,
   never a broadcast; a new attach closes the old one. A bounded buffer of recent output (e.g. 256 KiB) is
   replayed on attach (reconnect). Reading pauses while the socket's send buffer is full. Everything is ended on
   shutdown.
   Files: `libs/sessions.py`, `tests/test_lib_sessions.py`.
   Verified by unit tests on a fake PTY: two sockets never both receive; replay keeps order and bound; the cap
   holds; delete and shutdown leave no shell.

5. **Security rules** (done), each with its own test.
   **Owner's decision, 2026-12-07** (it replaces the password-for-everyone rule below): the security is against
   other machines, and must not cost the user friction. Local use (no opt-in: loopback listen, a loopback peer,
   no forwarding header) has no password. Under the opt-in a password, entered once per browser: logins last
   `BCTERMINAL_LOGIN_DAYS` (30) across restarts, kept as hashes bound to the password in
   `user/__bcterminal/logins.json`. `BCTERMINAL_PROXY_AUTH=1`, alone, is the other opt-in: no password, a login
   proxy on the same machine is the door (ComfyUI-Docker's Caddy, step 10), and only a loopback peer is answered.
   Origin / Sec-Fetch-Site hold in every mode; the Host allowlist holds in local use only, since under an opt-in
   the login stops DNS rebinding and a proxy may rewrite the Host. RunPod's proxy does (it hands ComfyUI an
   internal Host while the browser's Origin is `https://<pod>-<port>.proxy.runpod.net`: ComfyUI-Docker's
   `rootfs/ui/start.d/50-ui.sh`, and alstomli/llm-inference-server PR #14), so under an opt-in an Origin may
   also name a page in `BCTERMINAL_ALLOWED_HOSTS` or, with `RUNPOD_POD_ID` set, that pod's own proxy names.
   Chromium sends no `Sec-Fetch-Site` on a WebSocket handshake (checked 2026-12-07), so the Origin is the
   upgrade's only same-site signal.
   - Off unless every `--listen` address is loopback, or the opt-in `BCTERMINAL_ALLOW_REMOTE=1` is set. Off: the
     status route says why and every other route answers 403.
   - Its own password: `BCTERMINAL_PASSWORD` (12 characters or more), or generated at first start. The brief
     says "printed only to the server log", but ComfyUI serves its log at `/internal/logs` (Facts), so the
     password would be served by an HTTP route. The owner decides here (**decided: the recommendation**); recommendation: keep the generated
     password in a file only the process owner can read (0600) under
     `folder_paths.get_system_user_directory("bcterminal")`, which no HTTP route serves, and log only that file's
     path.
   - Login: entered once in the panel; compared in constant time (`hmac.compare_digest`); a random session token
     in a cookie with a pack-specific name (HttpOnly, SameSite=Strict, Path `/`, Secure over https), held in
     memory: a restart of ComfyUI asks again. Path `/` because the browser reaches the routes as
     `/api/bcterminal/...`, under a proxy's subpath too (Facts); a narrower path would drop the cookie.
   - Every rule is enforced inside the handlers (one shared check each handler calls first), never by a
     middleware keyed on a path prefix, which would miss the `/api` copy of each route.
   - Wrong passwords slow down: the delay doubles per failure up to a cap, counted per client address and in
     total (behind a proxy every client has one address), checked one at a time; a success resets it.
   - Host and Origin on every request and on the WebSocket upgrade: in local use the Host is a loopback name or
     a listen address; an Origin, when sent (always on the upgrade and on POST and DELETE), equals the Host (under
     an opt-in, or names a page as above); a state-changing request without one is refused;
     `Sec-Fetch-Site`, when sent, is `same-origin`. ComfyUI's own origin check is never relied on.
   - No command is ever taken from a request: requests carry shell ids, keystrokes for an attached shell and
     sizes; the shell and its arguments come from the server's environment.
   Files: `libs/security.py`, `tests/test_lib_security.py`.
   Verified by: a test per rule, among them: the password appears in no response and not in
   `app.logger.get_logs()`; a request body with a `command` or `shell` field changes nothing.

6. **Routes and lifecycle** (done; also `POST /bcterminal/logout` and `GET /bcterminal/vendor/{name}`; the real
   `PromptServer` test was not added, the pack was run on ComfyUI v0.47.0 by hand instead). `nodes/terminal.py` registers on `PromptServer.instance.routes`, called from the
   root `__init__`: `GET /bcterminal/status`, `POST /bcterminal/login`, `GET` and `POST /bcterminal/shells`,
   `DELETE /bcterminal/shells/{id}`, `GET /bcterminal/shells/{id}/ws`; ComfyUI also serves each under `/api`
   (Facts), the form the frontend calls through `api.apiURL`/`api.fetchApi`. On the socket, binary frames carry PTY
   bytes both ways and text frames carry JSON control messages (resize from the client; exit from the server).
   Every PTY is ended on ComfyUI's shutdown (the app's on_shutdown, and `atexit`). aiohttp joins the dev group at
   a version ComfyUI's requirements allow.
   Files: `nodes/terminal.py`, `__init__.py`, `tests/test_node_terminal.py`, `tests/test_package.py`.
   Verified by: route tests on an aiohttp test server that registers the routes the way ComfyUI's `add_routes`
   does, as registered and under `/api` (written from its behaviour, not copied: ComfyUI is GPL-3.0): every
   security rule end to end on both `/bcterminal/*` and `/api/bcterminal/*`, the WebSocket included; no child
   process left after the app shuts down. A test against ComfyUI's real `PromptServer` is not in the suite: its
   `server.py` imports `comfy.model_management`, so torch and ComfyUI's requirements, which the light suite
   leaves out. If the owner wants one (decided here), it is its own CI job with a pinned ComfyUI checkout
   (`COMFYUI_REF`) and CPU torch, as the other packs do, outside the local gate.

7. **Frontend** (done; checked in Chromium on ComfyUI v0.47.0: login, Ctrl+C, tabs, reload and replay, exit). `web/js/terminal.js` registers the `bottomPanelTabs` tab "Terminal". Inside: a VS Code-like
   strip (a tab per shell, `+`, `x`; a tab closes when its shell exits), xterm.js with the fit addon (a
   ResizeObserver sends each new size), reconnect with backoff and replay, the password form (once), and the
   reason when the pack is off.
   - Vendored at pinned versions with SHA-256 and licences: `@xterm/xterm` 6.0.0 and `@xterm/addon-fit` 0.11.0
     (the latest on 2026-12-05; check again here), their `.mjs` builds and `xterm.css`. A test checks the
     checksums. Check that `/extensions` does not list them and that they are served with a JavaScript MIME type
     on Python 3.10 to 3.14 and on Windows; otherwise a route of our own serves them.
   - Keys: read the frontend's keybinding code to see where it listens, and keep every key from it while the
     terminal has focus. Ctrl+C copies only when text is selected, otherwise it goes to the shell. On macOS
     Cmd+C and Cmd+V copy and paste, and Ctrl+C always goes to the shell.
   - Theme from ComfyUI's palette (its CSS variables), followed when the palette changes.
   Files: `web/js/terminal.js` (split only if it grows past one job), `web/vendor/`, `tests/web/*.test.mjs`,
   `.github/workflows/tests.yml` (Node 22 for `node --test`).
   Verified by `node --test` under stand-ins for ComfyUI's app, as ComfyUI-BCNodes' `tests/web/` does: key
   routing on macOS and elsewhere, tab state, reconnect and replay. A look in a browser only when the owner asks.

8. **README** (done): what it does, install (ComfyUI-Manager, the registry, git), settings (the environment variables),
   a SECURITY section (the model of step 5, what it protects and what it does not), the Licence section with
   xterm.js (MIT), links to the owner's other packs (https://github.com/0xBeycan/ComfyUI-BCNodes,
   https://github.com/0xBeycan/ComfyUI-BCVideoNodes). `docs/development.md` follows the final checks.
   Verified by: every setting and rule in the README exists in the code and has a test.

9. **Release** (on the owner's word). First the owner decides to make the repo public: the `pyproject.toml`
   URLs, the `[tool.comfy] Icon` URL (raw.githubusercontent.com), the Manager entry and git installs all need
   public access. Then `icon.png` (400x400, as the other packs) and `[tool.comfy] Icon`; the version the owner
   names, as a GitHub Release, which runs `publish.yml`. The registry may still mark the pack Flagged,
   as it did comfy-pilot and comfyui-rb-command; the README's security model is what its reviewers read. Then a
   pull request adding the pack to Comfy-Org/ComfyUI-Manager's `custom-node-list.json` (older Manager versions
   and git installs). When the owner calls it the first release, `alpha` opens from `main`.
   Verified by: the repo is public; the registry page and the Manager PR exist; `uv sync`, ruff and the suite
   pass on `main`.

10. **ComfyUI-Docker integration** (work in the owner's 0xBeycan/ComfyUI-Docker repo, after step 9). The ui
    image already runs ComfyUI on 127.0.0.1:18188 behind Caddy's login, so the pack needs one setting there:
    `BCTERMINAL_PROXY_AUTH=1` in the ui stage's `ENV` (hooks run as child processes, so `start.d` cannot set
    ComfyUI's environment). RunPod's names come from `RUNPOD_POD_ID`, vast.ai and local runs keep the Host. Then
    the image installs the pack, drops `/opt/comfyui_docker/web/terminal.js` and Caddy's `@terminals` handle.
    Check on a RunPod pod first: Caddy's `@foreign_origin` compares a request without `Sec-Fetch-Site` (every
    WebSocket handshake) against `{http.request.hostport}`; if RunPod's Host reaching Caddy is the internal one,
    it refuses the terminal's WebSocket, and the pod's public origin must be allowed there too. This pack never
    depends on the image and reads nothing image-specific.
    Verified by: the image's own checks and smoke test. Last: the lasting rules of this plan (the security
    model, the settings) move into the sections above, and this section is deleted.
