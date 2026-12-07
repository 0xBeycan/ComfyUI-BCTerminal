# ComfyUI-BCTerminal

A terminal in the ComfyUI web frontend's bottom panel, next to Logs, like VS Code's: a tab per shell, `+` opens
one, the `x` on a tab ends it. Ctrl+C reaches the shell, job control works (Ctrl+Z, `fg`, `&`), the terminal
follows the panel's size, a closed or reloaded page reconnects to its shells and sees their recent output, and
ComfyUI's shortcuts do not take the terminal's keys. It works in any install of ComfyUI 0.47.0 or later on Linux,
macOS and Windows, and it is safe by default: on only when ComfyUI listens on loopback addresses (or when you opt
in), and behind its own password.

The pack adds no nodes.

## Install

- **ComfyUI-Manager**: search for *ComfyUI-BCTerminal* and install, then restart ComfyUI.
- **Comfy Registry**: `comfy node install comfyui-bcterminal`.
- **git**: in `ComfyUI/custom_nodes/`, `git clone https://github.com/0xBeycan/ComfyUI-BCTerminal`, then restart
  ComfyUI. On Windows also install its one dependency into ComfyUI's Python: `python -m pip install -r
  ComfyUI-BCTerminal/requirements.txt` (pywinpty; Linux and macOS need nothing).

Then open the bottom panel (the terminal icon in the sidebar, or the Logs toggle) and pick the **Terminal** tab.

## First login

The terminal has its own password, separate from anything ComfyUI has.

- Set one with `BCTERMINAL_PASSWORD` (12 characters or more) before ComfyUI starts, or
- leave it unset: at its first start the pack generates one and keeps it in
  `ComfyUI/user/__bcterminal/password`, readable only by the user ComfyUI runs as (mode 0600; on Windows the
  folder's own permissions apply). ComfyUI's log shows that file's path, never the password (ComfyUI serves
  its log over HTTP, to the Logs tab).

Enter it once in the panel. The login lasts until ComfyUI restarts.

## Settings

Environment variables, read when ComfyUI starts. A wrong value does not stop ComfyUI: the terminal stays off and
the panel says which setting to fix.

| Variable | Default | What it does |
| --- | --- | --- |
| `BCTERMINAL_PASSWORD` | generated | The terminal's password, 12 characters or more. |
| `BCTERMINAL_ALLOW_REMOTE` | off | `1` turns the terminal on even when ComfyUI listens on a non-loopback address. Read [Security](#security) first. |
| `BCTERMINAL_ALLOWED_HOSTS` | none | With `BCTERMINAL_ALLOW_REMOTE=1`: the names (comma-separated) the browser may reach ComfyUI by, such as `comfy.example.com`. |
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

- **Off unless loopback.** The terminal is on only when every address ComfyUI listens on (`--listen`, by
  default `127.0.0.1`) is a loopback address. `--listen 0.0.0.0` (or any LAN or public address) turns it off,
  and the panel says why, unless you set `BCTERMINAL_ALLOW_REMOTE=1`. When off, every route but the status
  answers 403 and no shell can start.
- **Its own password**, compared in constant time. A login gives the browser a random session token in an
  HttpOnly, `SameSite=Strict` cookie (`Secure` over HTTPS), held only in memory: restarting ComfyUI logs everyone
  out. The password is never sent back by any route and never written to the log.
- **Wrong passwords slow down**: each failure doubles the wait before the next answer (from 0.5 s up to 30 s),
  counted per client address and in total, and attempts are checked one at a time. A success resets it.
- **Host and Origin checks on every request and on the WebSocket**: the `Host` must be a loopback name or
  address, one of ComfyUI's listen addresses, or (under the opt-in) a name in `BCTERMINAL_ALLOWED_HOSTS`, which
  stops DNS rebinding; an `Origin`, always required on POST, DELETE and the WebSocket upgrade, must match the
  Host; `Sec-Fetch-Site`, when the browser sends it, must be `same-origin`. A page on another site cannot use
  your logged-in terminal. This does not rely on ComfyUI's own origin check (which acts only on loopback hosts,
  and which `--enable-cors-header` turns off).
- **No command comes from a request.** Requests carry shell ids, keystrokes for a shell you are attached to, and
  terminal sizes. The shell and its arguments come only from the server's settings; a saved workflow or a
  frontend setting cannot choose them.
- **One viewer per shell.** A shell's output goes only to the one page attached to it, never broadcast; a
  second page that attaches takes it over and the first is told so.
- Shells end with ComfyUI, and `x` ends a shell with its whole process group (Windows: its process tree).

**What it does not do**

- It does not make an exposed ComfyUI safe. With `BCTERMINAL_ALLOW_REMOTE=1` the password is the only thing
  between the network and a shell: put ComfyUI behind HTTPS and an authenticating reverse proxy (or a VPN, or an
  SSH tunnel to a loopback ComfyUI, which needs no opt-in at all), and set a long `BCTERMINAL_PASSWORD`.
- It does not protect against other users or processes on the same machine that can read your files or reach
  loopback ports: they can read the password file of the same user, as they can read everything else of yours.
- It does not sandbox the shell: it is a full shell as ComfyUI's user. Other ComfyUI custom nodes run in the
  same process and are trusted the same way ComfyUI trusts them.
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
