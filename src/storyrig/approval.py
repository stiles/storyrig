"""Approval lock: a take a human has signed off on is not replaced silently.

Approvals live in ``approvals.json`` in the output directory. Each records the
cache key and audio hash of the approved take, so any run that would write
different audio for that scene is refused unless explicitly allowed.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from storyrig.config import Config
from storyrig.manifest import load_manifest
from storyrig.narration import (
    NarrationError,
    NarrationPlan,
    _json_bytes,
    _write_atomic,
    load_narration,
    resolve_output_dir,
)

APPROVALS_SCHEMA_VERSION = 1
APPROVALS_FILE = "approvals.json"


def load_approvals(output_dir: Path) -> dict[str, dict[str, Any]]:
    """Approved takes by scene ID. A damaged file is an error, never 'no lock'."""
    path = output_dir / APPROVALS_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise NarrationError(f"Cannot read {path}: {exc.strerror}") from exc
    try:
        document = json.loads(text)
        if document["schema_version"] != APPROVALS_SCHEMA_VERSION:
            raise ValueError("schema_version")
        scenes = document["scenes"]
        for entry in scenes.values():
            if not isinstance(entry["cache_key"], str):
                raise TypeError("cache_key")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise NarrationError(
            f"{path} is damaged or from another Storyrig version. Fix or delete it; "
            "deleting it removes every approval."
        ) from exc
    return scenes


def save_approvals(output_dir: Path, scenes: dict[str, dict[str, Any]]) -> None:
    path = output_dir / APPROVALS_FILE
    if not scenes:
        path.unlink(missing_ok=True)
        return
    document = {"schema_version": APPROVALS_SCHEMA_VERSION, "scenes": scenes}
    _write_atomic(path, _json_bytes(document))


def approval_conflicts(plan: NarrationPlan, approvals: dict[str, dict[str, Any]]) -> list[str]:
    """IDs of approved scenes whose audio this plan would replace."""
    return [
        item.scene.id
        for item in plan.scenes
        if item.request is not None
        and item.scene.id in approvals
        and (item.will_synthesize or item.key != approvals[item.scene.id]["cache_key"])
    ]


def approve(
    manifest_path: str | Path,
    *,
    scenes: list[str] | None = None,
    revoke: bool = False,
    output_dir: str | Path | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Approve the current take of every narrated scene, or of ``scenes``.

    ``revoke`` removes approvals instead. Approving needs a current narration,
    so what is approved is exactly what is on disk. Makes no provider request.
    """
    wanted = list(dict.fromkeys(scenes or []))
    if revoke:
        _, path = load_manifest(manifest_path)
        out = resolve_output_dir(path, output_dir)
        approvals = load_approvals(out)
        unknown = [s for s in wanted if s not in approvals]
        if unknown:
            raise NarrationError(f"Not approved, so nothing to revoke: {', '.join(unknown)}")
        changed = wanted or sorted(approvals)
        for scene_id in changed:
            del approvals[scene_id]
        save_approvals(out, approvals)
        return {"output_dir": str(out), "changed": changed, "approved": sorted(approvals)}

    outputs = load_narration(manifest_path, output_dir=output_dir, config=config)
    out = outputs.output_dir
    narrated = {s["id"]: s for s in outputs.document["scenes"] if s["kind"] == "narrated"}
    unknown = [s for s in wanted if s not in narrated]
    if unknown:
        raise NarrationError(f"Cannot approve unknown or silent scene(s): {', '.join(unknown)}")
    approvals = load_approvals(out)
    changed = []
    for scene_id in wanted or list(narrated):
        scene = narrated[scene_id]
        try:
            audio_sha256 = hashlib.sha256((out / scene["audio"]).read_bytes()).hexdigest()
        except OSError as exc:
            raise NarrationError(
                f"Audio for scene '{scene_id}' is missing. Run `storyrig narrate` first."
            ) from exc
        existing = approvals.get(scene_id)
        if existing and (existing["cache_key"], existing.get("audio_sha256")) == (
            scene["cache_key"],
            audio_sha256,
        ):
            continue
        approvals[scene_id] = {
            "cache_key": scene["cache_key"],
            "audio_sha256": audio_sha256,
            "files": [scene["audio"], scene["alignment"]],
            "approved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        changed.append(scene_id)
    save_approvals(out, approvals)
    return {"output_dir": str(out), "changed": changed, "approved": sorted(approvals)}
