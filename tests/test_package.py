"""The registration ComfyUI reads from the root __init__ (no nodes, the web directory, the routes only inside a
running server), and the vendored xterm.js: its checksums, its licences, and its absence from /extensions."""
import glob
import hashlib
import json
import os

import bcterminal
from bcterminal.nodes import terminal as node

PACK = os.path.dirname(bcterminal.__file__)

# npm: @xterm/xterm 6.0.0 and @xterm/addon-fit 0.11.0, the files unchanged from the tarballs (whose sha512 matched
# the registry's integrity field when they were vendored).
VENDORED = {
    "vendor/xterm/xterm.mjs": "b336ec65a086c056d4804b3d4c2347da5663d3f23c3f25be866467bd8857ad59",
    "vendor/xterm/xterm.css": "854a7c0fb70e8b1a083c16797ab827299fb18744f5ad34f227b48337e33293c6",
    "vendor/xterm/LICENSE": "b569f629d00f2626a8100df2a1798210535621e42164dfd426a6fe5aac7b0ccd",
    "vendor/addon-fit/addon-fit.mjs": "2d87e1bddc73be9111de8beee5370c3bb7aac9c94e18e6f245f02ca741ef1769",
    "vendor/addon-fit/LICENSE": "e256f01188af527e4d06d21d06fbf785ae9c50d4b328bf03cbe0ba7f0aa4228f",
}


def test_the_audit_asks_about_the_vendored_versions():
    # CI sends vendor/audit.json to OSV as it is (uv audit sees only uv.lock): it must name what is vendored.
    with open(os.path.join(PACK, "vendor", "audit.json"), encoding="utf-8") as file:
        queries = json.load(file)["queries"]
    assert {(q["package"]["ecosystem"], q["package"]["name"], q["version"]) for q in queries} == {
        ("npm", "@xterm/xterm", "6.0.0"), ("npm", "@xterm/addon-fit", "0.11.0")}


def test_registers_no_nodes():
    assert bcterminal.NODE_CLASS_MAPPINGS == {}
    assert bcterminal.NODE_DISPLAY_NAME_MAPPINGS == {}


def test_web_directory_exists():
    assert bcterminal.WEB_DIRECTORY == "./web"
    assert os.path.isdir(os.path.join(PACK, bcterminal.WEB_DIRECTORY))


def test_exports():
    assert bcterminal.__all__ == ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]


def test_register_routes_returns_at_once_outside_a_server():
    node.register_routes()  # no `server` module here: nothing is registered, nothing raises


def test_vendored_files_match_their_checksums():
    for path, digest in VENDORED.items():
        with open(os.path.join(PACK, path), "rb") as file:
            assert hashlib.sha256(file.read()).hexdigest() == digest, path
    for name, (path, _) in node.VENDOR_FILES.items():
        assert f"vendor/{path}" in VENDORED, name


def test_vendored_files_are_not_extensions():
    # ComfyUI's /extensions imports every **/*.js under WEB_DIRECTORY: vendor/ is outside it, and .mjs besides.
    web = os.path.join(PACK, "web")
    scripts = sorted(os.path.relpath(p, web).replace(os.sep, "/") for p in glob.glob(f"{web}/**/*.js", recursive=True))
    assert scripts == ["js/terminal.js", "js/terminal_core.js"]
