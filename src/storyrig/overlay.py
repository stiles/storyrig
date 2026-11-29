"""Caption images for burn-in, drawn with Pillow.

FFmpeg's own text filters depend on how it was built and are often missing,
so each cue is drawn here as a transparent strip and FFmpeg only overlays it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from storyrig.captions import DEFAULT_PRESET
from storyrig.config import Config, user_config_dir
from storyrig.manifest import Manifest
from storyrig.narration import NarrationError

_COLOR_KEYS = ("color", "stroke_color")


@dataclass(frozen=True)
class CaptionLook:
    """How burned-in captions are drawn. Sizes are in pixels of the frame."""

    font: Path | None  # None uses the font built into Pillow
    font_size: int
    color: str
    stroke_color: str
    stroke_width: int
    # Center of the caption block, as a fraction of frame height from the top.
    position: float
    # Space kept clear on the left and right, as a fraction of frame width.
    margin: float
    line_spacing: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "font": str(self.font) if self.font else "built-in",
            "font_size": self.font_size,
            "color": self.color,
            "stroke_color": self.stroke_color,
            "stroke_width": self.stroke_width,
            "position": self.position,
            "margin": self.margin,
            "line_spacing": self.line_spacing,
        }


def _is_color(value: Any) -> bool:
    text = str(value)
    return (
        len(text) == 7 and text[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in text[1:])
    )


def resolve_look(manifest: Manifest, config: Config, project_dir: Path) -> CaptionLook:
    """Drawing settings from the caption preset, with defaults scaled to the frame."""
    name = manifest.captions.preset or DEFAULT_PRESET
    if name not in config.captions:
        known = ", ".join(sorted(config.captions)) or "none defined"
        raise NarrationError(f"Unknown caption preset '{name}'. Known presets: {known}.")
    preset = dict(config.captions[name])
    for key in ("font_size", "position"):
        override = getattr(manifest.captions, key)
        if override is not None:
            preset[key] = override
    where = f"caption preset '{name}'"
    try:
        font_size = int(preset.get("font_size") or round(manifest.video.height * 0.03))
        stroke_width = int(
            preset["stroke_width"] if "stroke_width" in preset else round(font_size * 0.09)
        )
        position = float(preset.get("position", 0.7))
        margin = float(preset.get("margin", 0.08))
        line_spacing = float(preset.get("line_spacing", 1.2))
    except (TypeError, ValueError) as exc:
        raise NarrationError(f"{where}: sizes and positions must be numbers.") from exc
    if font_size <= 0 or stroke_width < 0 or line_spacing <= 0:
        raise NarrationError(f"{where}: font_size and line_spacing must be positive.")
    if not 0 <= position <= 1 or not 0 <= margin < 0.5:
        raise NarrationError(f"{where}: position must be 0 to 1 and margin 0 to 0.5.")
    colors = {
        key: str(preset.get(key, default))
        for key, default in zip(_COLOR_KEYS, ("#FFFFFF", "#000000"), strict=True)
    }
    for key, value in colors.items():
        if not _is_color(value):
            raise NarrationError(f"{where}: {key} must be a color like #FFFFFF.")

    font: Path | None = None
    if preset.get("font"):
        raw = Path(str(preset["font"])).expanduser()
        candidates = [raw] if raw.is_absolute() else [project_dir / raw, user_config_dir() / raw]
        font = next((c for c in candidates if c.is_file()), None)
        if font is None:
            raise NarrationError(
                f"{where}: font not found: {preset['font']}. Give an absolute path, or one "
                "relative to the manifest's folder or the Storyrig config folder."
            )
    return CaptionLook(
        font=font,
        font_size=font_size,
        color=colors["color"],
        stroke_color=colors["stroke_color"],
        stroke_width=stroke_width,
        position=position,
        margin=margin,
        line_spacing=line_spacing,
    )


def _load_font(look: CaptionLook) -> ImageFont.FreeTypeFont:
    try:
        if look.font is None:
            return ImageFont.load_default(look.font_size)
        return ImageFont.truetype(str(look.font), look.font_size)
    except OSError as exc:
        raise NarrationError(f"Cannot load caption font {look.font}: {exc}") from exc


def _strip(captions: list[dict[str, Any]], look: CaptionLook, height: int) -> tuple[int, int, int]:
    """Line height, strip height and top edge of the band every cue is drawn in."""
    pad = look.stroke_width + 2
    line_height = round(look.font_size * look.line_spacing)
    most_lines = max((len(c["lines"]) for c in captions), default=1)
    strip_height = most_lines * line_height + 2 * pad
    strip_height += strip_height % 2
    top = round(height * look.position - strip_height / 2)
    return line_height, strip_height, max(0, min(top, height - strip_height))


def caption_boxes(
    captions: list[dict[str, Any]], look: CaptionLook, *, width: int, height: int
) -> dict[int, tuple[int, int, int, int]]:
    """Where each cue's text lands in the frame, as (left, top, right, bottom) pixels."""
    font = _load_font(look)
    line_height, strip_height, top = _strip(captions, look, height)
    draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    boxes = {}
    for cue in captions:
        text_width = max(draw.textlength(line, font=font) for line in cue["lines"])
        half_width = text_width / 2 + look.stroke_width
        half_height = len(cue["lines"]) * line_height / 2
        middle = top + strip_height / 2
        boxes[cue["index"]] = (
            round(width / 2 - half_width),
            round(middle - half_height),
            round(width / 2 + half_width),
            round(middle + half_height),
        )
    return boxes


def draw_captions(
    captions: list[dict[str, Any]], look: CaptionLook, *, width: int, height: int, folder: Path
) -> dict[str, Any]:
    """Draw one transparent strip per cue, all the same size.

    Returns the strip's top edge and height, the image for each cue index, a
    blank strip for the gaps, and warnings for lines too wide for the margins.
    """
    font = _load_font(look)
    line_height, strip_height, top = _strip(captions, look, height)
    safe_width = width * (1 - 2 * look.margin)
    warnings: list[str] = []

    blank = folder / "blank.png"
    Image.new("RGBA", (width, strip_height), (0, 0, 0, 0)).save(blank)
    images: dict[int, Path] = {}
    for cue in captions:
        image = Image.new("RGBA", (width, strip_height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        lines = cue["lines"]
        first = (strip_height - len(lines) * line_height) / 2 + line_height / 2
        for row, line in enumerate(lines):
            if draw.textlength(line, font=font) + 2 * look.stroke_width > safe_width:
                warnings.append(
                    f'caption {cue["index"]} ("{line}") is wider than the frame\'s margins '
                    f"allow at font size {look.font_size}; lower captions.max_line_chars or "
                    "the preset's font_size"
                )
            draw.text(
                (width / 2, first + row * line_height),
                line,
                font=font,
                fill=look.color,
                anchor="mm",
                stroke_width=look.stroke_width,
                stroke_fill=look.stroke_color,
            )
        images[cue["index"]] = folder / f"cue-{cue['index']:04d}.png"
        image.save(images[cue["index"]])
    return {
        "top": top,
        "height": strip_height,
        "images": images,
        "blank": blank,
        "warnings": warnings,
    }
