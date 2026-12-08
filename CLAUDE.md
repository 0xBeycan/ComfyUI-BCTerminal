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
uv tool run ruff@0.17.6 check .
uv tool run ty@1.2.0 check
TESTMON_DATAFILE=/cache/testmon/comfyui-bcterminal python -m pytest tests --testmon -q -rs   # affected tests only; a skip is red
uv audit --locked --preview-features audit-command   # known vulnerabilities in uv.lock (OSV; needs the network)
```

`uv audit` covers `uv.lock` only; CI also audits each platform (`pywinpty` is Windows-only) and the vendored
xterm.js, whose versions `vendor/audit.json` lists. Raising a vendored version updates that file too.

Every tool is pinned to an exact version, here and in `.github/workflows/` (ruff, ty, uv 0.13.13 as ComfyUI-Docker's
images carry it, Node 22.23.5 in CI, the actions), each raised as its own change. ty takes the Python version from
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
after the security model below:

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
- A bug found in ComfyUI or its frontend: the pack fixes it for itself where it needs it. The fix turns itself off
  when ComfyUI has the upstream fix: it checks for the fix itself (the behaviour the fix changes), so the same work
  never runs twice and nobody has to track it; it may be deleted later, when that code is touched anyway.
- The owner is told in one message: what the bug is, where it is (the file and the lines), and the pack's fix; then
  asked whether to report it upstream. Nothing is done on GitHub unless the owner asks: no search, no fork, no
  branch, no issue, no pull request. Reporting upstream is never part of a change to this pack, a contributor's
  included.
- When the owner asks to report it: a cheap check first, in a clone of ComfyUI (or ComfyUI_frontend): the one on the
  machine if there is one, fetched first, else a new clone. `git log -L` on the lines that cause it shows the commit
  and pull request that wrote them (on purpose or not), and one `gh pr list --search` on that file shows a fix
  already open or merged.
- The pull request is opened last: its branch waits until the pack's release that carries the fix is out, and the
  pull request links that release (the same fix, already shipped in the pack). The two checks above run again just
  before it is opened. The branch starts from Comfy-Org's `master` (`main` for the frontend) and is pushed to a fork;
  the fork's default branch stays as it is. It follows the rules that repo's review bot enforces: its AGENTS.md, the
  guides its `.coderabbit.yaml` names for the touched files, and its pull request template. Its commits carry no AI
  co-author trailer and do not mention AI. A first pull request from the fork runs no CI until a maintainer approves
  it, and waiting runs fail after 30 days, so the pull request asks the maintainer of the touched code to approve
  them. A security vulnerability goes the way the repo's security policy says, not into a public pull request.

## Licences

- The code is MIT (`LICENSE`). Vendored third-party code keeps its licence file next to it, and the README's
  Licence section names it.

## Security model

The pack's main selling point; `README.md`'s Security section is its user-facing form. Each rule has a test.

- Three modes. Local (no opt-in): on only when every `--listen` address is loopback, each request from a loopback
  peer with no forwarding header, no password. `BCTERMINAL_ALLOW_REMOTE=1`: a password (`BCTERMINAL_PASSWORD`,
  12+ characters, or generated into `user/__bcterminal/password`, 0600, only its path logged), entered once per
  browser; logins last `BCTERMINAL_LOGIN_DAYS` across restarts, kept as hashes bound to the password in
  `user/__bcterminal/logins.json`. `BCTERMINAL_PROXY_AUTH=1`: no password, a login proxy on the same machine is
  the door, only a loopback peer is answered, and a request for a Host it does not know carries the proxy's
  forwarding header. Off: the status route says why, every other route answers 403.
- Every rule is enforced inside the handlers through one shared check, never by a middleware keyed on a path
  prefix, which would miss the `/api` copy of each route.
- Origin and Sec-Fetch-Site in every mode: an Origin is required on POST, DELETE and the WebSocket upgrade and
  must equal the Host (under an opt-in, or name a page in `BCTERMINAL_ALLOWED_HOSTS`, or, with `RUNPOD_POD_ID`
  set, that pod's own proxy names, since RunPod's proxy rewrites the Host); `Sec-Fetch-Site`, when sent, is
  `same-origin`. Chromium sends no `Sec-Fetch-Site` on a WebSocket handshake, so the Origin is the upgrade's only
  same-site signal. The Host allowlist (loopback or a listen address) holds in local use. Under
  `BCTERMINAL_ALLOW_REMOTE=1` the login stops DNS rebinding. Under `BCTERMINAL_PROXY_AUTH=1` the proxy's mark
  does: a request whose Host is not loopback, a listen address, a `BCTERMINAL_ALLOWED_HOSTS` name or the pod's
  RunPod name must carry a forwarding header, which every login proxy adds and a page's WebSocket cannot (a
  rebinding page's fetch can add one, so it may start or end shells, never use one); no Host setting is needed,
  so RunPod's internal Host and vast.ai's IP work as they are. ComfyUI's own origin check is never relied on.
- The password and tokens compare in constant time; wrong passwords double the delay up to 30 s, per client and
  in total, one at a time. The cookie is HttpOnly, SameSite=Strict, Path `/`, Secure over HTTPS.
- No command is taken from a request: requests carry shell ids, keystrokes for an attached shell, and sizes.
- One WebSocket per shell gets its output, never a broadcast. Every shell ends with ComfyUI.

## Release (remaining)

`v0.1.0` is released and published to the Comfy Registry (`comfyui-bcterminal`, publisher `beycanai`). Remaining,
on the owner's word: a pull request adding the pack to Comfy-Org/ComfyUI-Manager's `custom-node-list.json`. Then
`alpha` opens from `main` and this section is deleted.
