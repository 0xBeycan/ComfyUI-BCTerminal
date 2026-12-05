"""The registration ComfyUI reads from the root __init__: no nodes, the web directory."""
import os

import bcterminal


def test_registers_no_nodes():
    assert bcterminal.NODE_CLASS_MAPPINGS == {}
    assert bcterminal.NODE_DISPLAY_NAME_MAPPINGS == {}


def test_web_directory_exists():
    assert bcterminal.WEB_DIRECTORY == "./web"
    assert os.path.isdir(os.path.join(os.path.dirname(bcterminal.__file__), bcterminal.WEB_DIRECTORY))


def test_exports():
    assert bcterminal.__all__ == ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
