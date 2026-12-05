"""ComfyUI-BCTerminal: a terminal in ComfyUI's bottom panel. Registration only.

The pack registers no nodes. In development: nothing is registered yet (CLAUDE.md, "Start here").
"""

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}

# the frontend: web/js/, loaded by ComfyUI
WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
