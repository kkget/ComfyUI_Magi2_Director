"""MAGI-2 Director. Adapted from AIMixer/ComfyUI_MiniMaxH3_Director under Apache-2.0."""

import sys

from .director import MAGI2Director, MAGI2DirectorPlan

NODE_CLASS_MAPPINGS = {
    "MAGI2Director": MAGI2Director,
    "MAGI2DirectorPlan": MAGI2DirectorPlan,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "MAGI2Director": "MAGI-2 Director · 导演台",
    "MAGI2DirectorPlan": "MAGI-2 Director · 分镜预检",
}
WEB_DIRECTORY = "./web"

_server = getattr(sys.modules.get("server"), "PromptServer", None)
if getattr(_server, "instance", None) is not None:
    from .routes import register
    register(_server.instance)

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
