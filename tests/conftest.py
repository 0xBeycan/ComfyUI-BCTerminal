"""Binds the pack the way ComfyUI loads it: the repo root imported from its __init__.py as the
package `bcterminal`, so the tests import pack code as `bcterminal.<module>` and its relative
imports resolve. This is the root __init__'s only execution in a test process: the plugin below keeps pytest
from importing the repo root itself.
"""
import importlib.util
import os
import sys

import pytest

PACK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

if "bcterminal" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("bcterminal", os.path.join(PACK, "__init__.py"),
                                                   submodule_search_locations=[PACK])
    assert _spec is not None and _spec.loader is not None
    _package = importlib.util.module_from_spec(_spec)
    sys.modules["bcterminal"] = _package
    _spec.loader.exec_module(_package)


class _RepoRootAsDirectory:
    """The repo root is pytest's rootdir (pyproject.toml), so pytest-testmon, which traces only files under the
    rootdir, sees the pack's modules. The root is also the ComfyUI package entry (its __init__.py does relative
    imports), which pytest would import as a Package before the first test; this collects it as a plain directory.
    Registered as a plugin: pytest asks only the conftest files above a directory how to collect it."""

    @pytest.hookimpl(tryfirst=True)
    def pytest_collect_directory(self, path, parent):
        if str(path) == PACK:
            return pytest.Dir.from_parent(parent, path=path)


# A backend's tests run only on its platform. They are left out of collection, not skipped: CI counts a skip as a
# failure (a skip means a dependency is missing).
collect_ignore = ["test_lib_pty_unix.py"] if sys.platform == "win32" else ["test_lib_pty_windows.py"]


def pytest_configure(config):
    config.pluginmanager.register(_RepoRootAsDirectory())
