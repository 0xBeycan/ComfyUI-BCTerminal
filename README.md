# ComfyUI-BCTerminal

A terminal in the ComfyUI web frontend's bottom panel, next to Logs, like VS Code's: a tab per shell, `+` opens
one, the `x` on a tab ends it. Ctrl+C reaches the shell, the terminal follows the panel's size, a closed or
reloaded page reconnects to its shells, and ComfyUI's shortcuts do not take the terminal's keys. It works in any
install of ComfyUI 0.47.0 or later on Linux, macOS and Windows, and it is safe by default: on only when ComfyUI listens on loopback
addresses (or when you opt in), and behind its own password.

**In development: the pack does nothing yet.** This README describes what it will be; the install, the settings
and the security model are documented here before the first release.

## Documentation

- [Development](docs/development.md): the development environment and the checks.

## Licence

MIT ([`LICENSE`](LICENSE)).
