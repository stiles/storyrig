"""FFmpeg assembly: scene visuals plus narration become one video file.

The timeline is the only clock. Every scene is cut to its exact frame count,
taken from absolute positions, so the picture cannot drift from the audio.
Visuals are never sped up or slowed down, and are cropped only on request.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any

from storyrig.audio import AudioToolError, _ffmpeg
from storyrig.capture import PAGE_SUFFIXES, CaptureError, current_clip
from storyrig.config import Config
from storyrig.manifest import Manifest
from storyrig.narration import NarrationError, load_narration, record_stage
from storyrig.overlay import draw_captions, resolve_look
from storyrig.timeline import build_timeline

VIDEO_FILE = "video.mp4"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
# AAC is written in fixed blocks, so the audio track may end a little late.
_AUDIO_TOLERANCE_MS = 50


class RenderError(Exception):
    """The video could not be assembled or failed its checks."""


def _run(command: list[str], what: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=3600, check=True)
    except subprocess.CalledProcessError as exc:
        detail = "\n".join(exc.stderr.strip().splitlines()[-8:])
        raise RenderError(f"{what} failed:\n{detail}") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise RenderError(f"{what} failed: {exc}") from exc


def probe(path: Path) -> dict[str, Any]:
    """Streams and container of a media file, as reported by FFprobe."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise AudioToolError(
            "ffprobe was not found. Install FFmpeg (for example `brew install ffmpeg`) "
            "and run `storyrig doctor`."
        )
    out = _run(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        f"ffprobe on {path}",
    )
    try:
        data = json.loads(out.stdout)
        data["streams"], data["format"]  # noqa: B018
    except (ValueError, KeyError) as exc:
        raise RenderError(f"ffprobe could not describe {path}.") from exc
    return data


def _video_stream(info: dict[str, Any]) -> dict[str, Any] | None:
    return next((s for s in info["streams"] if s.get("codec_type") == "video"), None)


def _seconds(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _scene_filter(
    index: int, *, kind: str, fit: str, width: int, height: int, fps: str, frames: int, bg: str
) -> str:
    if fit == "cover":
        size = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    else:
        size = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={bg}"
        )
    steps = [f"fps={fps}"] if kind == "video" else []
    steps += [size, "setsar=1", "format=yuv420p"]
    if kind == "video":
        # A clip shorter than its scene holds its last frame; it is never slowed.
        steps.append("tpad=stop_mode=clone:stop=-1")
    steps += [f"trim=end_frame={frames}", "setpts=PTS-STARTPTS"]
    return f"[{index}:v]{','.join(steps)}[v{index}]"


def plan_render(
    manifest: Manifest, manifest_path: Path, timeline: dict[str, Any], output_dir: Path
) -> tuple[list[dict[str, Any]], list[str]]:
    """Resolve each scene to a visual, a fit and a frame count. No encoding."""
    video = manifest.video
    if video.width % 2 or video.height % 2:
        raise RenderError(
            f"video size {video.width} × {video.height} must be even in both dimensions "
            "to encode as H.264."
        )
    by_id = {s.id: s for s in manifest.scenes}
    base = manifest_path.parent
    problems: list[str] = []
    warnings: list[str] = []
    probed: dict[Path, dict[str, Any]] = {}
    scenes: list[dict[str, Any]] = []
    for entry in timeline["scenes"]:
        scene = by_id[entry["id"]]
        label = f"scene '{scene.id}'"
        if entry["duration_frames"] <= 0:
            warnings.append(f"{label} is shorter than one frame and is not shown")
            continue
        if not scene.visual:
            problems.append(f"{label} has no visual")
            continue
        path = (base / scene.visual).resolve()
        suffix = path.suffix.lower()
        if not path.is_file():
            problems.append(f"{label}: visual not found: {scene.visual}")
            continue
        if suffix in PAGE_SUFFIXES:
            # An HTML scene is shown through the clip `storyrig capture` made of it.
            try:
                path = current_clip(manifest, manifest_path, timeline, output_dir, scene.id)
            except (NarrationError, CaptureError) as exc:
                problems.append(str(exc))
                continue
            suffix = path.suffix
        if suffix not in IMAGE_SUFFIXES | VIDEO_SUFFIXES:
            problems.append(f"{label}: unsupported visual type '{suffix}': {scene.visual}")
            continue
        kind = "image" if suffix in IMAGE_SUFFIXES else "video"
        fit = scene.fit or video.fit
        if path not in probed:
            probed[path] = probe(path)
        stream = _video_stream(probed[path])
        if stream is None:
            problems.append(f"{label}: no picture found in {scene.visual}")
            continue
        if Fraction(stream["width"], stream["height"]) != Fraction(video.width, video.height):
            effect = "cropped to fill the frame" if fit == "cover" else "padded to fit the frame"
            warnings.append(
                f"{label}: {scene.visual} is {stream['width']} × {stream['height']}, not the "
                f"frame's shape; it is {effect} (fit: {fit})"
            )
        if kind == "video":
            length = _seconds(stream.get("duration")) or _seconds(
                probed[path]["format"].get("duration")
            )
            slot = entry["duration_ms"] / 1000
            if length is not None and length < slot - 0.05:
                warnings.append(
                    f"{label}: clip runs {length:.2f} s but the scene runs {slot:.2f} s; "
                    "its last frame is held"
                )
            elif length is not None and length > slot + 0.05:
                warnings.append(
                    f"{label}: clip runs {length:.2f} s but the scene runs {slot:.2f} s; "
                    "the end of the clip is cut"
                )
        scenes.append(
            {
                "id": scene.id,
                "path": path,
                "kind": kind,
                "fit": fit,
                "frames": entry["duration_frames"],
            }
        )
    if problems:
        raise RenderError(
            "Cannot render:\n" + "\n".join(f"  {p}" for p in problems) + "\n"
            "Every scene needs a `visual` that exists: a still, a clip or a captured HTML page."
        )
    if not scenes:
        raise RenderError("Cannot render: no scene is long enough to show.")
    return scenes, warnings


def caption_segments(
    timeline: dict[str, Any], drawn: dict[str, Any]
) -> tuple[list[tuple[Path, int]], list[str]]:
    """Lay cue images and blank gaps end to end across the whole video.

    Each segment is an image and a frame count taken from the timeline's
    absolute frame numbers, so captions stay locked to the picture.
    """
    segments: list[tuple[Path, int]] = []
    warnings: list[str] = []
    cursor = 0
    for cue in timeline["captions"]:
        start, end = max(cue["start_frame"], cursor), cue["end_frame"]
        if end <= start:
            warnings.append(f"caption {cue['index']} is shorter than one frame and is not shown")
            continue
        if start > cursor:
            segments.append((drawn["blank"], start - cursor))
        segments.append((drawn["images"][cue["index"]], end - start))
        cursor = end
    if timeline["duration_frames"] > cursor:
        segments.append((drawn["blank"], timeline["duration_frames"] - cursor))
    return segments, warnings


def ffmpeg_command(
    scenes: list[dict[str, Any]],
    manifest: Manifest,
    audio_path: Path,
    target: Path,
    *,
    captions: list[tuple[Path, int]] | None = None,
    captions_top: int = 0,
) -> list[str]:
    video = manifest.video
    fps = str(video.fps)
    bg = "0x" + video.background.lstrip("#")
    command = [_ffmpeg(), "-v", "error", "-nostdin", "-y"]
    filters = []
    for index, scene in enumerate(scenes):
        if scene["kind"] == "image":
            command += ["-loop", "1", "-framerate", fps]
        command += ["-i", str(scene["path"])]
        filters.append(
            _scene_filter(
                index,
                kind=scene["kind"],
                fit=scene["fit"],
                width=video.width,
                height=video.height,
                fps=fps,
                frames=scene["frames"],
                bg=bg,
            )
        )
    joined = "".join(f"[v{i}]" for i in range(len(scenes)))
    picture = "[v]" if not captions else "[scenes]"
    filters.append(f"{joined}concat=n={len(scenes)}:v=1:a=0{picture}")
    inputs = len(scenes)
    if captions:
        for offset, (image, frames) in enumerate(captions):
            index = inputs + offset
            command += ["-loop", "1", "-framerate", fps, "-i", str(image)]
            filters.append(
                f"[{index}:v]format=rgba,trim=end_frame={frames},setpts=PTS-STARTPTS[c{index}]"
            )
        joined = "".join(f"[c{inputs + i}]" for i in range(len(captions)))
        filters.append(f"{joined}concat=n={len(captions)}:v=1:a=0[captions]")
        filters.append(f"[scenes][captions]overlay=0:{captions_top}:format=auto,format=yuv420p[v]")
        inputs += len(captions)
    command += ["-i", str(audio_path)]
    command += ["-filter_complex", ";".join(filters)]
    command += ["-map", "[v]", "-map", f"{inputs}:a"]
    command += ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]
    command += ["-r", fps, "-c:a", "aac", "-b:a", "192k"]
    command += ["-movflags", "+faststart", "-f", "mp4", str(target)]
    return command


def check_video(path: Path, manifest: Manifest, timeline: dict[str, Any]) -> dict[str, Any]:
    """Compare the encoded file with the timeline. Raises on any mismatch."""
    video = manifest.video
    info = probe(path)
    picture = _video_stream(info)
    sound = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
    problems = []
    if picture is None or sound is None:
        raise RenderError("The rendered file is missing its picture or its audio.")
    if (picture["width"], picture["height"]) != (video.width, video.height):
        problems.append(
            f"size is {picture['width']} × {picture['height']}, expected "
            f"{video.width} × {video.height}"
        )
    fps = Fraction(str(video.fps))
    if Fraction(picture.get("avg_frame_rate", "0/1")) != fps:
        problems.append(f"frame rate is {picture.get('avg_frame_rate')}, expected {video.fps}")
    frames = int(picture.get("nb_frames") or 0)
    if frames != timeline["duration_frames"]:
        problems.append(f"{frames} frames, expected {timeline['duration_frames']}")
    frame_ms = float(1000 / fps)
    audio_ms = (_seconds(sound.get("duration")) or 0) * 1000
    if abs(audio_ms - timeline["duration_ms"]) > max(frame_ms, _AUDIO_TOLERANCE_MS):
        problems.append(
            f"audio runs {audio_ms:.0f} ms, expected {timeline['duration_ms']} ms "
            "to within one frame"
        )
    if problems:
        raise RenderError("The rendered video failed its checks: " + "; ".join(problems) + ".")
    return {
        "width": picture["width"],
        "height": picture["height"],
        "fps": video.fps,
        "frames": frames,
        "duration_ms": timeline["duration_ms"],
        "audio_duration_ms": round(audio_ms),
        "video_codec": picture.get("codec_name"),
        "audio_codec": sound.get("codec_name"),
    }


def render_video(
    manifest_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    burn_captions: bool | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Assemble ``video.mp4`` from built narration and the manifest's visuals.

    Requires ``narrate`` for the current manifest. Makes no provider request.
    Captions are drawn into the picture when ``burn_captions`` is true, or
    when it is left unset and the manifest sets ``captions.burn_in``.
    The file is encoded beside its destination, checked with FFprobe and only
    then moved into place, so a failed render never replaces a good video.
    """
    outputs = load_narration(manifest_path, output_dir=output_dir, config=config)
    manifest, out = outputs.manifest, outputs.output_dir
    timeline, _ = build_timeline(outputs)
    audio_path = out / timeline["audio"]["master"]
    if not audio_path.is_file():
        raise NarrationError(
            f"{audio_path} is missing. Run `storyrig narrate` first (cached scenes cost nothing)."
        )
    scenes, warnings = plan_render(manifest, outputs.manifest_path, timeline, out)
    burn = manifest.captions.burn_in if burn_captions is None else burn_captions
    if burn and not manifest.captions.enabled:
        raise RenderError("Captions are disabled in the manifest, so there is nothing to burn in.")
    look = resolve_look(manifest, outputs.config, outputs.manifest_path.parent) if burn else None

    target = out / VIDEO_FILE
    staging = out / f".{VIDEO_FILE}.{os.getpid()}.tmp"
    existed = target.exists()
    with tempfile.TemporaryDirectory(prefix="storyrig-captions-") as folder:
        segments, top = None, 0
        if look is not None and timeline["captions"]:
            drawn = draw_captions(
                timeline["captions"],
                look,
                width=manifest.video.width,
                height=manifest.video.height,
                folder=Path(folder),
            )
            segments, skipped = caption_segments(timeline, drawn)
            warnings += drawn["warnings"] + skipped
            top = drawn["top"]
        command = ffmpeg_command(
            scenes, manifest, audio_path, staging, captions=segments, captions_top=top
        )
        try:
            _run(command, "ffmpeg")
            checks = check_video(staging, manifest, timeline)
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)

    files = {VIDEO_FILE: "replaced" if existed else "created"}
    record_stage(out, "render", files, warnings)
    return {
        **checks,
        "scenes": len(scenes),
        "captions_burned_in": len(timeline["captions"]) if burn else 0,
        "caption_look": look.to_dict() if look else None,
        "file": str(target),
        "files": files,
        "warnings": warnings,
        "output_dir": str(out),
    }
