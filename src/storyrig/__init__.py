"""Storyrig: narration and timing toolkit for narrated videos and explainers."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("storyrig")
except PackageNotFoundError:  # running from a source tree without installation
    __version__ = "0.0.0"

from storyrig.approval import approve  # noqa: E402
from storyrig.build import build, new_production  # noqa: E402
from storyrig.captions import write_captions  # noqa: E402
from storyrig.capture import capture  # noqa: E402
from storyrig.manifest import Manifest, ManifestError, load_manifest  # noqa: E402
from storyrig.narration import NarrationError, narrate, plan_narration  # noqa: E402
from storyrig.preview import preview  # noqa: E402
from storyrig.render import render_video  # noqa: E402
from storyrig.timeline import write_timeline  # noqa: E402

__all__ = [
    "Manifest",
    "ManifestError",
    "NarrationError",
    "__version__",
    "approve",
    "build",
    "capture",
    "load_manifest",
    "narrate",
    "new_production",
    "plan_narration",
    "preview",
    "render_video",
    "write_captions",
    "write_timeline",
]
