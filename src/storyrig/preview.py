"""Safe-area previews: frames of the rendered video under a platform's interface.

One frame per scene is pulled from ``video.mp4`` and the parts of the frame
the platform draws over are shaded on top, with an outline where that
moment's caption sits. Captions that land under the interface are reported
as warnings, so the check does not depend on anyone looking at the images.
"""

from __future__ import annotations

import io
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from storyrig.audio import _ffmpeg
from storyrig.config import Config
from storyrig.manifest import Manifest
from storyrig.narration import NarrationError, load_narration, record_stage
from storyrig.overlay import caption_boxes, resolve_look
from storyrig.render import VIDEO_FILE, RenderError, check_video
from storyrig.timeline import build_timeline

PREVIEW_DIR = "preview"
DEFAULT_PLATFORM = "tiktok"
CONTACT_FILE = "contact.png"
_SHADE = (220, 38, 38, 70)
_EDGE = (220, 38, 38, 255)
_CAPTION_EDGE = (250, 204, 21, 255)

Box = tuple[int, int, int, int]


def resolve_zones(config: Config, platform: str, manifest: Manifest) -> list[tuple[str, Box]]:
    """The platform's covered boxes, scaled from its reference size to the frame."""
    if platform not in config.safe_areas:
        known = ", ".join(sorted(config.safe_areas)) or "none defined"
        raise RenderError(f"Unknown platform '{platform}'. Known safe areas: {known}.")
    preset = config.safe_areas[platform]
    where = f"safe area '{platform}'"
    try:
        ref_width, ref_height = (float(v) for v in preset["reference"])
        zones = [(str(z["name"]), [float(v) for v in z["box"]]) for z in preset["covered"]]
    except (KeyError, TypeError, ValueError) as exc:
        raise RenderError(
            f"{where}: needs `reference: [width, height]` and `covered`, a list of "
            "`name` and `box: [left, top, right, bottom]`."
        ) from exc
    if ref_width <= 0 or ref_height <= 0 or any(len(box) != 4 for _, box in zones):
        raise RenderError(f"{where}: reference must be positive and each box four numbers.")
    sx, sy = manifest.video.width / ref_width, manifest.video.height / ref_height
    return [
        (name, (round(x0 * sx), round(y0 * sy), round(x1 * sx), round(y1 * sy)))
        for name, (x0, y0, x1, y1) in zones
    ]


def _overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def caption_collisions(
    captions: list[dict[str, Any]],
    boxes: dict[int, Box],
    zones: list[tuple[str, Box]],
    platform: str,
) -> list[str]:
    """One warning per covered zone that any caption runs under."""
    warnings = []
    for name, zone in zones:
        hits = [c for c in captions if _overlaps(boxes[c["index"]], zone)]
        if hits:
            first = hits[0]
            warnings.append(
                f"{len(hits)} of {len(captions)} caption(s) run under {platform}'s {name}, "
                f'starting with caption {first["index"]} ("{" / ".join(first["lines"])}"); '
                "move captions.position or shorten captions.max_line_chars"
            )
    return warnings


def sample_frame(scene: dict[str, Any], captions: list[dict[str, Any]]) -> tuple[int, dict | None]:
    """The frame that stands for a scene: the middle of its last caption.

    By then an animated scene has drawn most of what it will draw. A scene
    with no caption is sampled at its middle.
    """
    own = [c for c in captions if c["scene"] == scene["id"] and c["end_frame"] > c["start_frame"]]
    if own:
        cue = own[-1]
        return (cue["start_frame"] + cue["end_frame"] - 1) // 2, cue
    return scene["start_frame"] + (scene["duration_frames"] - 1) // 2, None


def grab_frame(video: Path, frame: int, fps: float) -> Image.Image:
    """Decode one frame of the video, addressed by its frame number."""
    # Half a frame past the frame's start, so rounding cannot pick a neighbor.
    seconds = float((frame + Fraction(1, 2)) / Fraction(str(fps)))
    command = [_ffmpeg(), "-v", "error", "-nostdin", "-ss", f"{seconds:.6f}", "-i", str(video)]
    command += ["-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"]
    result = subprocess.run(command, capture_output=True)
    if result.returncode != 0 or not result.stdout:
        detail = result.stderr.decode(errors="replace").strip()
        raise RenderError(f"Cannot read frame {frame} of {video}: {detail or 'no picture'}")
    return Image.open(io.BytesIO(result.stdout)).convert("RGBA")


def annotate(
    frame: Image.Image, zones: list[tuple[str, Box]], caption: Box | None, label: str
) -> Image.Image:
    """Shade the covered zones, outline the caption and label the frame."""
    width, height = frame.size
    layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    line = max(2, round(width / 360))
    font = ImageFont.load_default(max(12, round(height * 0.016)))
    for name, box in zones:
        draw.rectangle(box, fill=_SHADE, outline=_EDGE, width=line)
        draw.text(
            (box[0] + 3 * line, box[1] + 2 * line),
            name,
            font=font,
            fill="#FFFFFF",
            stroke_width=line,
            stroke_fill="#7F1D1D",
        )
    if caption is not None:
        draw.rectangle(caption, outline=_CAPTION_EDGE, width=line)
    draw.text(
        (width - 3 * line, height - 2 * line),
        label,
        font=font,
        fill="#FFFFFF",
        anchor="rd",
        stroke_width=line,
        stroke_fill="#000000",
    )
    return Image.alpha_composite(frame, layer).convert("RGB")


def contact_sheet(images: list[Image.Image], *, columns: int = 4, thumb_width: int = 360) -> Image:
    """All previews side by side, in scene order."""
    width, height = images[0].size
    thumb = (thumb_width, round(height * thumb_width / width))
    gap = 12
    columns = min(columns, len(images))
    rows = -(-len(images) // columns)
    sheet = Image.new(
        "RGB",
        (columns * thumb[0] + (columns + 1) * gap, rows * thumb[1] + (rows + 1) * gap),
        "#111827",
    )
    for index, image in enumerate(images):
        x = gap + (index % columns) * (thumb[0] + gap)
        y = gap + (index // columns) * (thumb[1] + gap)
        sheet.paste(image.resize(thumb, Image.Resampling.LANCZOS), (x, y))
    return sheet


def preview(
    manifest_path: str | Path,
    *,
    platform: str | None = None,
    output_dir: str | Path | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Write ``preview/<scene>.png`` and a contact sheet from the rendered video.

    Requires ``render`` for the current manifest. Makes no provider request.
    The platform comes from the argument, then ``defaults.platform`` in the
    config, then TikTok.
    """
    outputs = load_narration(manifest_path, output_dir=output_dir, config=config)
    manifest, out = outputs.manifest, outputs.output_dir
    timeline, _ = build_timeline(outputs)
    video = out / VIDEO_FILE
    if not video.is_file():
        raise NarrationError(f"{video} is missing. Run `storyrig render` first.")
    try:
        check_video(video, manifest, timeline)
    except RenderError as exc:
        raise RenderError(
            f"{video} does not match the current timeline; run `storyrig render` again. ({exc})"
        ) from exc

    platform = platform or str(outputs.config.defaults.get("platform") or DEFAULT_PLATFORM)
    zones = resolve_zones(outputs.config, platform, manifest)
    size = {"width": manifest.video.width, "height": manifest.video.height}
    captions = timeline["captions"] if manifest.captions.enabled else []
    boxes: dict[int, Box] = {}
    warnings: list[str] = []
    if captions:
        look = resolve_look(manifest, outputs.config, outputs.manifest_path.parent)
        boxes = caption_boxes(captions, look, **size)
        warnings += caption_collisions(captions, boxes, zones, platform)

    folder = out / PREVIEW_DIR
    folder.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}
    frames = []
    annotated = []
    for scene in timeline["scenes"]:
        if scene["duration_frames"] <= 0:
            continue
        number, cue = sample_frame(scene, captions)
        image = annotate(
            grab_frame(video, number, manifest.video.fps),
            zones,
            boxes[cue["index"]] if cue else None,
            f"{scene['id']} · frame {number}",
        )
        name = f"{PREVIEW_DIR}/{scene['id']}.png"
        files[name] = "replaced" if (out / name).exists() else "created"
        image.save(out / name)
        annotated.append(image)
        frames.append({"scene": scene["id"], "frame": number, "file": str(out / name)})
    if not annotated:
        raise RenderError("Cannot preview: no scene is long enough to show.")
    stale = [p for p in folder.glob("*.png") if f"{PREVIEW_DIR}/{p.name}" not in files]
    for path in stale:
        if path.name != CONTACT_FILE:
            path.unlink()
    contact = folder / CONTACT_FILE
    files[f"{PREVIEW_DIR}/{CONTACT_FILE}"] = "replaced" if contact.exists() else "created"
    contact_sheet(annotated).save(contact)

    record_stage(out, "preview", files, warnings)
    return {
        "platform": platform,
        "zones": [{"name": name, "box": list(box)} for name, box in zones],
        "frames": frames,
        "contact_sheet": str(contact),
        "files": files,
        "warnings": warnings,
        "output_dir": str(out),
    }
