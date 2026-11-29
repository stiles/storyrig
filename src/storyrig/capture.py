"""Capture HTML scenes into clips, frame by frame, with a headless browser.

A scene whose ``visual`` is an ``.html`` page is drawn by that page. The page
defines ``renderAt(ms)``, which draws the scene at one moment, and optionally
``setup(context)``, which receives the scene's timing first. Each frame of the
scene is requested by its exact time and screenshotted, so the clip has the
scene's exact frame count and never depends on real-time playback.

The browser is an optional dependency: install ``storyrig[capture]``.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

from storyrig.audio import _ffmpeg
from storyrig.config import Config
from storyrig.manifest import Manifest
from storyrig.narration import (
    NarrationError,
    _json_bytes,
    _write_atomic,
    load_narration,
    record_stage,
)
from storyrig.timeline import build_timeline

CAPTURE_SCHEMA_VERSION = 1
CAPTURES_DIR = "captures"
PAGE_SUFFIXES = {".html", ".htm"}


class CaptureError(Exception):
    """An HTML scene could not be captured."""


def is_page(visual: str | None) -> bool:
    return bool(visual) and Path(visual).suffix.lower() in PAGE_SUFFIXES


def clip_path(output_dir: Path, scene_id: str) -> Path:
    return output_dir / CAPTURES_DIR / f"{scene_id}.mp4"


def _relative(items: list[dict[str, Any]], start_ms: int, keys: tuple[str, ...]) -> list[dict]:
    return [
        {
            **{k: item[k] for k in keys},
            "start_ms": item["start_ms"] - start_ms,
            "end_ms": item["end_ms"] - start_ms,
        }
        for item in items
    ]


def scene_job(
    manifest: Manifest, manifest_path: Path, timeline: dict[str, Any], scene_id: str
) -> dict[str, Any]:
    """Everything needed to capture one scene, plus a fingerprint of it."""
    scene = next(s for s in manifest.scenes if s.id == scene_id)
    entry = next(s for s in timeline["scenes"] if s["id"] == scene_id)
    base = manifest_path.parent
    page = (base / scene.visual).resolve()
    if not page.is_file():
        raise CaptureError(f"scene '{scene_id}': page not found: {scene.visual}")
    data: Any = None
    data_bytes = b""
    if scene.data:
        try:
            data_bytes = (base / scene.data).read_bytes()
            data = json.loads(data_bytes)
        except OSError as exc:
            raise CaptureError(f"scene '{scene_id}': data not found: {scene.data}") from exc
        except ValueError as exc:
            raise CaptureError(f"scene '{scene_id}': {scene.data} is not valid JSON.") from exc

    start_ms = entry["start_ms"]
    fps = Fraction(str(manifest.video.fps))
    # Scene-relative time of each frame, from absolute frame numbers.
    times = [
        float((entry["start_frame"] + n) * 1000 / fps - start_ms)
        for n in range(entry["duration_frames"])
    ]
    captions = [c for c in timeline["captions"] if c["scene"] == scene_id]
    context = {
        "scene": {
            "id": scene_id,
            "text": entry.get("text"),
            "duration_ms": entry["duration_ms"],
            "audio_end_ms": entry["audio_end_ms"] - start_ms,
            "duration_frames": entry["duration_frames"],
            "words": _relative(entry["words"], start_ms, ("text",)),
            "captions": _relative(captions, start_ms, ("lines",)),
        },
        "video": timeline["video"],
        "data": data,
    }
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "version": CAPTURE_SCHEMA_VERSION,
                "page": hashlib.sha256(page.read_bytes()).hexdigest(),
                "data": hashlib.sha256(data_bytes).hexdigest(),
                "context": context,
                "times": times,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return {
        "id": scene_id,
        "page": page,
        "context": context,
        "times": times,
        "fingerprint": fingerprint,
    }


def is_current(output_dir: Path, job: dict[str, Any]) -> bool:
    clip = clip_path(output_dir, job["id"])
    try:
        record = json.loads(clip.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return clip.is_file() and record.get("fingerprint") == job["fingerprint"]


def page_scenes(manifest: Manifest, timeline: dict[str, Any]) -> list[str]:
    """IDs of scenes drawn by an HTML page that are long enough to show."""
    shown = {s["id"] for s in timeline["scenes"] if s["duration_frames"] > 0}
    return [s.id for s in manifest.scenes if is_page(s.visual) and s.id in shown]


def _launch(playwright: Any) -> Any:
    """The installed Chrome if there is one, else Playwright's own Chromium."""
    errors = []
    for options in ({"channel": "chrome"}, {}):
        try:
            return playwright.chromium.launch(**options)
        except Exception as exc:  # noqa: BLE001 - Playwright raises its own Error type
            errors.append(str(exc).splitlines()[0])
    raise CaptureError(
        "No browser could be started. Install Google Chrome, or run "
        f"`playwright install chromium`. ({'; '.join(errors)})"
    )


def _capture_scene(browser: Any, job: dict[str, Any], video: dict[str, Any], target: Path) -> None:
    label = f"scene '{job['id']}'"
    fps = str(video["fps"])
    command = [_ffmpeg(), "-v", "error", "-nostdin", "-y", "-f", "image2pipe", "-framerate", fps]
    command += ["-c:v", "png", "-i", "-"]
    # Lossless, so the picture is compressed only once, at render.
    command += ["-c:v", "libx264", "-preset", "veryfast", "-qp", "0", "-pix_fmt", "yuv420p"]
    command += ["-r", fps, "-f", "mp4", str(target)]
    page = browser.new_page(
        viewport={"width": video["width"], "height": video["height"]}, device_scale_factor=1
    )
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    encoder = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        page.goto(job["page"].as_uri())
        page.evaluate("document.fonts.ready.then(() => true)")
        if problems:
            raise CaptureError(f"{label}: the page raised an error: {problems[0]}")
        if not page.evaluate("typeof window.renderAt === 'function'"):
            raise CaptureError(f"{label}: {job['page'].name} does not define window.renderAt(ms).")
        page.evaluate(
            "context => (typeof window.setup === 'function' ? window.setup(context) : null)",
            job["context"],
        )
        for ms in job["times"]:
            page.evaluate("ms => window.renderAt(ms)", ms)
            if problems:
                raise CaptureError(
                    f"{label}: the page raised an error at {ms:.0f} ms: {problems[0]}"
                )
            encoder.stdin.write(page.screenshot(type="png"))
    except CaptureError:
        raise
    except BrokenPipeError as exc:
        detail = encoder.stderr.read().decode(errors="replace").strip()
        raise CaptureError(f"{label}: ffmpeg stopped while encoding: {detail}") from exc
    except Exception as exc:  # noqa: BLE001 - Playwright raises its own Error type
        raise CaptureError(f"{label}: {str(exc).splitlines()[0]}") from exc
    finally:
        page.close()
        if encoder.stdin and not encoder.stdin.closed:
            encoder.stdin.close()
        encoder.wait()
    if encoder.returncode != 0:
        detail = encoder.stderr.read().decode(errors="replace").strip()
        raise CaptureError(f"{label}: ffmpeg could not encode the frames: {detail}")


def capture(
    manifest_path: str | Path,
    *,
    scenes: list[str] | None = None,
    force: bool = False,
    output_dir: str | Path | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Capture every HTML scene whose clip is missing or out of date.

    Requires ``narrate`` for the current manifest. Makes no provider request.
    A clip is reused when its page, data and timing are unchanged; ``force``
    captures again regardless, for pages that load other files.
    """
    outputs = load_narration(manifest_path, output_dir=output_dir, config=config)
    manifest, out = outputs.manifest, outputs.output_dir
    timeline, _ = build_timeline(outputs)
    available = page_scenes(manifest, timeline)
    unknown = [s for s in scenes or [] if s not in available]
    if unknown:
        raise CaptureError(f"Not an HTML scene in this manifest: {', '.join(unknown)}")
    jobs = [
        scene_job(manifest, outputs.manifest_path, timeline, scene_id)
        for scene_id in (scenes or available)
    ]
    pending = [job for job in jobs if force or not is_current(out, job)]
    files: dict[str, str] = {}
    if pending:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise CaptureError(
                "Capturing HTML scenes needs Playwright. Install it with "
                "`uv tool install 'storyrig[capture]'` or `pip install 'storyrig[capture]'`."
            ) from exc
        (out / CAPTURES_DIR).mkdir(parents=True, exist_ok=True)
        with sync_playwright() as playwright:
            browser = _launch(playwright)
            try:
                for job in pending:
                    clip = clip_path(out, job["id"])
                    staging = clip.with_name(f".{clip.name}.{os.getpid()}.tmp")
                    existed = clip.exists()
                    try:
                        _capture_scene(browser, job, timeline["video"], staging)
                        os.replace(staging, clip)
                    finally:
                        staging.unlink(missing_ok=True)
                    record = {
                        "schema_version": CAPTURE_SCHEMA_VERSION,
                        "scene": job["id"],
                        "page": str(job["page"]),
                        "frames": len(job["times"]),
                        "fingerprint": job["fingerprint"],
                    }
                    _write_atomic(clip.with_suffix(".json"), _json_bytes(record))
                    name = f"{CAPTURES_DIR}/{clip.name}"
                    files[name] = "replaced" if existed else "created"
            finally:
                browser.close()
    record_stage(out, "capture", files, [])
    return {
        "captured": [job["id"] for job in pending],
        "reused": [job["id"] for job in jobs if job not in pending],
        "frames": sum(len(job["times"]) for job in pending),
        "files": files,
        "warnings": [],
        "output_dir": str(out),
    }


def current_clip(
    manifest: Manifest, manifest_path: Path, timeline: dict[str, Any], out: Path, scene_id: str
) -> Path:
    """The captured clip for a scene, or an error saying how to make it."""
    job = scene_job(manifest, manifest_path, timeline, scene_id)
    if not is_current(out, job):
        raise NarrationError(
            f"scene '{scene_id}' is drawn by an HTML page and has no current capture. "
            "Run `storyrig capture` first."
        )
    return clip_path(out, scene_id)
