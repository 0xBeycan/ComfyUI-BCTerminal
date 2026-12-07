# ComfyUI-BCTerminal

A terminal in the ComfyUI web frontend's bottom panel, next to Logs, like VS Code's: a tab per shell, `+` opens
one, the `x` on a tab ends it. Ctrl+C reaches the shell, job control works (Ctrl+Z, `fg`, `&`), the terminal
follows the panel's size, a closed or reloaded page reconnects to its shells and sees their recent output, and
ComfyUI's shortcuts do not take the terminal's keys. It works in any install of ComfyUI 0.47.0 or later on Linux,
macOS and Windows, and it is safe by default: on your own machine it just opens, and it never opens to other
machines unless you say so, and then behind a password you enter once per browser.

The pack adds no nodes.

## Install

- **ComfyUI-Manager**: search for *ComfyUI-BCTerminal* and install, then restart ComfyUI.
- **Comfy Registry**: `comfy node install comfyui-bcterminal`.
- **git**: in `ComfyUI/custom_nodes/`, `git clone https://github.com/0xBeycan/ComfyUI-BCTerminal`, then install its
  requirements into the Python ComfyUI runs on and restart ComfyUI:
  `uv pip install --python /path/to/comfyui/python -r ComfyUI-BCTerminal/requirements.txt`
  (`--python`: ComfyUI's venv `python`, or the portable build's `python_embeded/python.exe`; left out
  with ComfyUI's venv active).

Needs ComfyUI 0.47.0 or later on Python 3.10 or later.

Then open the bottom panel (the terminal icon in the sidebar, or the Logs toggle) and pick the **Terminal** tab.

## Where it opens, and the password

- **On your own machine** (ComfyUI listening on `127.0.0.1`, its default): the terminal just opens. No password:
  other machines cannot reach it, and web pages cannot use it (see [Security](#security)).
- **On a server or a pod** reached from elsewhere (`--listen 0.0.0.0`, a proxy, a tunnel): the terminal stays
  off, and says so, until you set `BCTERMINAL_ALLOW_REMOTE=1`. Then it asks for a password **once per browser**:
  the login lasts `BCTERMINAL_LOGIN_DAYS` (30 days), across ComfyUI restarts, and your browser's password
  manager can fill it in. The password is `BCTERMINAL_PASSWORD` (12 characters or more; set it in the pod's
  template), or, left unset, one the pack generates at first start into `ComfyUI/user/__bcterminal/password`
  (readable only by ComfyUI's user; ComfyUI's log shows the file's path, never the password).
- **Behind a login proxy on the same machine** (Caddy or nginx with a login, an OAuth proxy, with ComfyUI on
  `127.0.0.1` behind it; a pod image that puts its own login in front of ComfyUI): `BCTERMINAL_PROXY_AUTH=1`,
  and nothing else. No second password: the proxy's login is the door, and the terminal answers only requests
  that come through it.
- **RunPod**: its proxy hands ComfyUI an internal `Host`, so the terminal also accepts the pod's own proxy names
  (`https://<RUNPOD_POD_ID>-<port>.proxy.runpod.net`) by itself. Another proxy that rewrites the `Host` needs
  the page's public name in `BCTERMINAL_ALLOWED_HOSTS`; the panel's error names it.

## Settings

Environment variables, read when ComfyUI starts. A wrong value does not stop ComfyUI: the terminal stays off and
the panel says which setting to fix.

| Variable | Default | What it does |
| --- | --- | --- |
| `BCTERMINAL_ALLOW_REMOTE` | off | `1` lets other machines use the terminal (a server, a pod), behind the password. Read [Security](#security) first. |
| `BCTERMINAL_PASSWORD` | generated | With `BCTERMINAL_ALLOW_REMOTE=1`: the password, 12 characters or more. |
| `BCTERMINAL_LOGIN_DAYS` | `30` | How long a login lasts, across ComfyUI restarts (0 to 365; 0: until ComfyUI stops). |
| `BCTERMINAL_PROXY_AUTH` | off | `1` turns the terminal on without a password, for a login proxy on the same machine in front of ComfyUI; only requests through it (from a loopback address) are answered. |
| `BCTERMINAL_ALLOWED_HOSTS` | none | Under `BCTERMINAL_ALLOW_REMOTE=1` or `BCTERMINAL_PROXY_AUTH=1`: the public names (comma-separated) of the terminal's page when a proxy rewrites the `Host`, such as `comfy.example.com`. Not needed when the proxy keeps the `Host`, nor for RunPod's own proxy names. |
| `BCTERMINAL_SHELL` | see below | The shell and its arguments, such as `/bin/zsh -l` or `cmd.exe`. |
| `BCTERMINAL_MAX_SHELLS` | `10` | The most shells that run at once (1 to 100). |
| `BCTERMINAL_REPLAY_KIB` | `256` | How much recent output (KiB) each shell keeps for a reconnecting page (0 to 16384). |

The default shell: on Linux and macOS `$SHELL`, else your login shell, else `/bin/sh`; on Windows PowerShell
(`pwsh` when installed, else Windows PowerShell), as VS Code. Shells start in ComfyUI's base directory, with
ComfyUI's environment minus the `BCTERMINAL_*` variables, and `TERM=xterm-256color`.

## Keys

- Every key goes to the shell while the terminal has focus; ComfyUI's shortcuts do not see them.
- Linux and Windows: Ctrl+C copies when text is selected, otherwise interrupts; Ctrl+V pastes.
- macOS: Cmd+C and Cmd+V copy and paste; Ctrl+C always goes to the shell.

## Security

A terminal is code execution as the user ComfyUI runs as: anyone who can use it can do anything that user can.
The pack's job is to make sure that is only you.

**What it does**

- **Local by default.** Without an opt-in the terminal is on only when every address ComfyUI
  listens on (`--listen`, by default `127.0.0.1`) is a loopback address, and each request must come straight
  from this machine: a request that a reverse proxy or tunnel forwarded (it carries `X-Forwarded-For`,
  `Forwarded`, `X-Real-IP` and the like) is refused. `--listen 0.0.0.0` turns it off, and the panel says why.
- **A password only where others can reach it.** Under `BCTERMINAL_ALLOW_REMOTE=1`: compared in constant time; a login gives the
  browser a random token in an HttpOnly, `SameSite=Strict` cookie (`Secure` over HTTPS) for
  `BCTERMINAL_LOGIN_DAYS`. The server keeps only a hash of each token bound to the password (`logins.json`
  next to the password file, readable only by ComfyUI's user): the file logs no one in, and a new password ends
  every login. The password is never sent back by any route and never written to the log.
- **Wrong passwords slow down**: each failure doubles the wait before the next answer (from 0.5 s up to 30 s),
  counted per client address and in total, and attempts are checked one at a time. A success resets it.
- **Or a login proxy.** Under `BCTERMINAL_PROXY_AUTH=1` the proxy's login replaces the password, and the
  terminal answers only requests from a loopback address, that is, through the proxy on this machine: a
  request that reaches ComfyUI around the proxy is refused. A request for any name other than a loopback one
  (or a listen address, a name in `BCTERMINAL_ALLOWED_HOSTS`, the RunPod pod's own) must also carry the
  `X-Forwarded-For` (or `Forwarded`, ...) header the proxy adds, which a web page's WebSocket cannot send.
- **Host and Origin checks on every request and on the WebSocket**, in every mode. An `Origin`, always required
  on POST, DELETE and the WebSocket upgrade, must match the `Host` (under an opt-in, or name a page in
  `BCTERMINAL_ALLOWED_HOSTS` or the RunPod pod's own proxy); `Sec-Fetch-Site`, when the browser sends it, must
  be `same-origin`. A web page on another site cannot use your terminal. In local use the `Host` must also be a
  loopback name or address or one of ComfyUI's listen addresses, which stops DNS rebinding (a page on another
  site pointing its own name at your machine); with `BCTERMINAL_ALLOW_REMOTE=1` the login does that (a page on
  another name has no login there), with `BCTERMINAL_PROXY_AUTH=1` the proxy's header does, so a proxy may
  rewrite the `Host`. This does not rely on ComfyUI's own origin check (which acts only on loopback hosts, and
  which `--enable-cors-header` turns off).
- **No command comes from a request.** Requests carry shell ids, keystrokes for a shell you are attached to, and
  terminal sizes. The shell and its arguments come only from the server's settings; a saved workflow or a
  frontend setting cannot choose them.
- **One viewer per shell.** A shell's output goes only to the one page attached to it, never broadcast; a
  second page that attaches takes it over and the first is told so.
- Shells end with ComfyUI, and `x` ends a shell with its whole process group (Windows: its process tree).

**What it does not do**

- It does not make an exposed ComfyUI safe. With `BCTERMINAL_ALLOW_REMOTE=1` the password is the only thing
  between the network and a shell (with `BCTERMINAL_PROXY_AUTH=1`, the proxy's login is: a proxy without a login
  hands a shell to everyone who reaches it): put ComfyUI behind
  HTTPS and an authenticating reverse proxy (or a VPN, or an SSH tunnel to a loopback ComfyUI, which needs no
  opt-in at all), and set a long `BCTERMINAL_PASSWORD`.
- It does not protect against other users or processes on the same machine: in local use anything that runs on
  the machine can reach loopback ports, as it can reach ComfyUI itself. On a machine shared with people you do
  not trust, use `BCTERMINAL_ALLOW_REMOTE=1` and a password even locally.
- A reverse proxy on the same machine that forwards other machines' requests to a loopback ComfyUI **without**
  any forwarding header and with the Host rewritten to `127.0.0.1` (a bare nginx `proxy_pass`) looks like local
  use. Put such a proxy behind its own login, or have it send `X-Forwarded-For` (most do).
- With `BCTERMINAL_PROXY_AUTH=1`, a web page that points its own name at your machine (DNS rebinding; Chrome
  and Edge block it) can start or end shells, since a page may add `X-Forwarded-For` to its own requests, but
  never see or type into one: the WebSocket cannot carry that header.
- It does not sandbox the shell: it is a full shell as ComfyUI's user. Other ComfyUI custom nodes run in the same
  process and are trusted the same way ComfyUI trusts them.
- Over plain HTTP (not loopback) the password and the cookie cross the network unencrypted.

## Documentation

- [Development](docs/development.md): the development environment and the checks.

## More packs

- [ComfyUI-BCNodes](https://github.com/0xBeycan/ComfyUI-BCNodes)
- [ComfyUI-BCVideoNodes](https://github.com/0xBeycan/ComfyUI-BCVideoNodes)

## Licence

MIT ([`LICENSE`](LICENSE)). Vendored, unchanged, with their licences next to them:

- [xterm.js](https://github.com/xtermjs/xterm.js) 6.0.0 (`@xterm/xterm`), MIT: `vendor/xterm/`
- [@xterm/addon-fit](https://github.com/xtermjs/xterm.js/tree/master/addons/addon-fit) 0.11.0, MIT:
  `vendor/addon-fit/`
