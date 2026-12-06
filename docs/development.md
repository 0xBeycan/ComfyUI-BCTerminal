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
```

pytest's config is `[tool.pytest]` in `pyproject.toml`, so the repo root is its rootdir and pytest-testmon traces the
pack's modules. The repo root is itself a package: `tests/conftest.py` collects it as a plain directory and binds it
as `bcterminal`, the way ComfyUI loads it.
