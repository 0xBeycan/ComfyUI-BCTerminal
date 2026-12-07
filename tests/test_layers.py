"""The layer rules of CLAUDE.md: ComfyUI's modules are imported only in nodes/, libs/ never imports nodes/, every
import of pack code is relative, and at module level only the standard library and pack modules (nodes/ may
import aiohttp inside a guarded try)."""
import ast
import os
import sys

import pytest

PACK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFYUI = {"server", "folder_paths", "comfy", "aiohttp", "nodes", "execution", "app", "comfy_execution"}
PACK_TOP = {"libs", "nodes", "tests", "bcterminal"}
THIRD_PARTY = {"winpty"}  # pywinpty, Windows only, imported where it is used


def sources():
    for folder in ("libs", "nodes"):
        for name in sorted(os.listdir(os.path.join(PACK, folder))):
            if name.endswith(".py"):
                yield f"{folder}/{name}"
    yield "__init__.py"


def imports(path):
    """(module, level, at module level, inside a try) for every import in the file."""
    with open(os.path.join(PACK, path), encoding="utf-8") as file:
        tree = ast.parse(file.read())
    found = []

    def visit(node, top, guarded):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Import):
                found.extend((alias.name, 0, top, guarded) for alias in child.names)
            elif isinstance(child, ast.ImportFrom):
                found.append((child.module or "", child.level, top, guarded))
            inner_top = top and not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            visit(child, inner_top, guarded or isinstance(child, ast.Try))

    visit(tree, True, False)
    return found


@pytest.mark.parametrize("path", list(sources()))
def test_layer_rules(path):
    for module, level, top, guarded in imports(path):
        root = module.split(".")[0]
        if level:
            # libs/ never reaches nodes/
            assert not (path.startswith("libs/") and (root == "nodes" or level > 1)), f"{path} imports {module}"
            continue
        assert root not in PACK_TOP, f"{path}: pack code is imported relatively, not as {module}"
        if root in COMFYUI:
            assert path.startswith("nodes/"), f"{path} imports ComfyUI's {module}: only nodes/ may"
            assert not top or (root == "aiohttp" and guarded), f"{path} imports {module} at module level"
            continue
        if root in THIRD_PARTY:
            assert not top, f"{path} imports {module} at module level"
            continue
        assert root in sys.stdlib_module_names, f"{path} imports {module}, outside the standard library"


def test_importing_the_pack_starts_nothing():
    import bcterminal

    assert bcterminal.NODE_CLASS_MAPPINGS == {}
