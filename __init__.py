"""ComfyUI-BCTerminal: a terminal in ComfyUI's bottom panel. Registration only.

The pack registers no nodes: the frontend (web/js/) and the routes (nodes/terminal.py), which start no shell until
a logged-in page asks for one.
"""
# ty sees the repo root as a folder, not the package ComfyUI imports it as
from .nodes.terminal import register_routes  # ty: ignore[import-not-found]

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}

# the frontend: web/js/, loaded by ComfyUI
WEB_DIRECTORY = "./web"

register_routes()

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
