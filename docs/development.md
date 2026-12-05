# Development

The repository layout and its rules are in [CLAUDE.md](../CLAUDE.md), the one place they are kept.

## Install

Python 3.14 (the latest patch except 3.14.1) through [uv](https://docs.astral.sh/uv/), from the repo root:

```
uv sync
```

`uv sync` creates `.venv` from `pyproject.toml` and `uv.lock`, with the `dev` group (pytest, pytest-testmon). The pack itself
runs on the Python of the ComfyUI it is installed in, 3.10 or later.

## Checks

From the repo root:

```
uvx ruff check .                                # lint
uvx ty@1.2.0 check                              # typecheck, against requires-python (3.10)
uv run python -m pytest tests --testmon -q -rs  # the tests a change affects; a skip is a failure
uv run python -m pytest tests -q -rs            # every test, as CI runs them
```

Run pytest as `python -m pytest tests`: `tests/pytest.ini` anchors pytest's rootdir at `tests/`, because the repo
root is itself a package, and `tests/conftest.py` binds it as `bcterminal`, the way ComfyUI loads it.
