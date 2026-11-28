"""Renderer-neutral timeline: the narration is the master clock.

Times are integer milliseconds. Frame numbers are derived from absolute
millisecond positions (never by adding up per-scene frame counts), rounding
half up, so consecutive scenes always meet on the same frame.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any

from storyrig.alignment import words_from_alignment
from storyrig.captions import build_cues, resolve_style
from storyrig.config import Config
from storyrig.narration import _json_bytes, _write_atomic, load_narration, record_stage

TIMELINE_SCHEMA_VERSION = 1


def ms_to_frame(ms: int, fps: float) -> int:
    """Frame index at a millisecond position, rounding half up."""
    return int(Fraction(ms) * Fraction(str(fps)) / 1000 + Fraction(1, 2))


def build_timeline(outputs: Any) -> tuple[dict[str, Any], list[str]]:
    manifest, document = outputs.manifest, outputs.document
    fps = manifest.video.fps
    warnings: list[str] = []
    captions: list[dict[str, Any]] = []
    if manifest.captions.enabled:
        cues, warnings = build_cues(
            document, outputs.alignments, resolve_style(manifest, outputs.config)
        )
        for cue in cues:
            captions.append(
                {
                    **cue.to_dict(),
                    "start_frame": ms_to_frame(cue.start_ms, fps),
                    "end_frame": ms_to_frame(cue.end_ms, fps),
                }
            )

    scenes = []
    for scene in document["scenes"]:
        slot_end_ms = scene["end_ms"] + scene["pause_after_ms"]
        start_frame = ms_to_frame(scene["start_ms"], fps)
        end_frame = ms_to_frame(slot_end_ms, fps)
        words = []
        if scene["kind"] == "narrated":
            for word in words_from_alignment(outputs.alignments[scene["id"]]):
                end = min(scene["start_ms"] + word.end_ms, scene["end_ms"])
                start = min(scene["start_ms"] + word.start_ms, end)
                words.append({"text": word.text, "start_ms": start, "end_ms": end})
        scenes.append(
            {
                "id": scene["id"],
                "kind": scene["kind"],
                # The scene's slot: its audio (or silence) plus the pause after it.
                "start_ms": scene["start_ms"],
                "end_ms": slot_end_ms,
                "duration_ms": slot_end_ms - scene["start_ms"],
                "audio_end_ms": scene["end_ms"],
                "pause_after_ms": scene["pause_after_ms"],
                "start_frame": start_frame,
                "end_frame": end_frame,
                "duration_frames": end_frame - start_frame,
                "visual": scene.get("visual"),
                "text": scene.get("text"),
                "display_text": scene.get("display_text"),
                "audio": scene.get("audio"),
                "words": words,
                "captions": [c["index"] for c in captions if c["scene"] == scene["id"]],
            }
        )

    total_ms = document["total_duration_ms"]
    timeline = {
        "schema_version": TIMELINE_SCHEMA_VERSION,
        "id": document["id"],
        "project": document.get("project"),
        "video": {"width": manifest.video.width, "height": manifest.video.height, "fps": fps},
        "audio": document["audio"],
        "duration_ms": total_ms,
        "duration_frames": ms_to_frame(total_ms, fps),
        "frame_rounding": "frame = floor(ms * fps / 1000 + 0.5), from absolute positions; "
        "end frames are exclusive",
        "paths_relative_to": {"visual": "manifest", "audio": "output directory"},
        "scenes": scenes,
        "captions": captions,
    }
    return timeline, warnings


def write_timeline(
    manifest_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Write timeline.json from built narration. Requires ``narrate`` first."""
    outputs = load_narration(manifest_path, output_dir=output_dir, config=config)
    timeline, warnings = build_timeline(outputs)
    out = outputs.output_dir
    files = {"timeline.json": _write_atomic(out / "timeline.json", _json_bytes(timeline))}
    record_stage(out, "timeline", files, warnings)
    return {
        "scenes": len(timeline["scenes"]),
        "captions": len(timeline["captions"]),
        "duration_ms": timeline["duration_ms"],
        "duration_frames": timeline["duration_frames"],
        "files": files,
        "warnings": warnings,
        "output_dir": str(out),
    }
