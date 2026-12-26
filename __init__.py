"""DELUXE AI ART · Video Intelligence Studio: analyse any video shot by shot, inside one ComfyUI node."""
import logging
from pathlib import Path

LOG = logging.getLogger("DELUXE Video Intelligence Studio")
WEB_DIRECTORY = "./web_extension"
__version__ = "1.0.0"


class DeluxeVIStudio:
    """The studio lives inside this node. It has no sockets: add it, load a video in its window, press Analyze."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {}}

    RETURN_TYPES = ()
    FUNCTION = "nothing"
    CATEGORY = "DELUXE AI ART/Video Intelligence"
    DESCRIPTION = "Analyse any video shot by shot: cuts, descriptions, storyboard and prompts. Everything happens inside this node."

    def nothing(self):
        return ()


NODE_CLASS_MAPPINGS = {"DeluxeVIStudio": DeluxeVIStudio}
NODE_DISPLAY_NAME_MAPPINGS = {"DeluxeVIStudio": "DELUXE AI ART · Video Intelligence Studio"}

try:
    import folder_paths
    from server import PromptServer

    from .studio import Studio, make_routes

    _studio = Studio(Path(folder_paths.get_output_directory()) / "DELUXE_Video_Intelligence_Studio",
                     folder_paths.get_input_directory())
    make_routes(_studio, PromptServer.instance.routes)
except Exception:
    LOG.exception("[DELUXE Video Intelligence Studio] The studio could not start")
