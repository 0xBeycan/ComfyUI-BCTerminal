"""Binds the pack the way ComfyUI loads it: the repo root imported from its __init__.py as the
package `bcterminal`, so the tests import pack code as `bcterminal.<module>` and its relative
imports resolve. This is the root __init__'s only execution in a test process: tests/pytest.ini
anchors pytest's rootdir at tests/, so pytest itself never imports the repo root.
"""
import importlib.util
import os
import sys

PACK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

if "bcterminal" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("bcterminal", os.path.join(PACK, "__init__.py"),
                                                   submodule_search_locations=[PACK])
    assert _spec is not None and _spec.loader is not None
    _package = importlib.util.module_from_spec(_spec)
    sys.modules["bcterminal"] = _package
    _spec.loader.exec_module(_package)
