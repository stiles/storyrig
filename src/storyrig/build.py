"""Whole-production commands: run every stage in order, or start a new one."""

from __future__ import annotations

import re
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from storyrig.captions import write_captions
from storyrig.capture import capture, is_page
from storyrig.config import Config
from storyrig.manifest import ManifestError, load_manifest, parse_manifest
from storyrig.narration import narrate
from storyrig.providers.base import Provider
from storyrig.render import render_video
from storyrig.timeline import write_timeline

MANIFEST_NAME = "production.yaml"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def build(
    manifest_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    offline: bool = False,
    burn_captions: bool | None = None,
    provider: Provider | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Run narrate, captions, timeline, capture and render, stopping at the first failure.

    Narration is paid for any scene not in the cache, exactly as with
    ``narrate``; ``offline`` refuses instead. The video is rendered when at
    least one scene has a visual, and skipped for a narration-only manifest.
    HTML scenes are captured first; clips that are still current are reused.
    """
    report = narrate(
        manifest_path, output_dir=output_dir, offline=offline, provider=provider, config=config
    )
    stages: dict[str, Any] = {"narrate": report}
    stages["captions"] = write_captions(manifest_path, output_dir=output_dir, config=config)
    stages["timeline"] = write_timeline(manifest_path, output_dir=output_dir, config=config)
    manifest, _ = load_manifest(manifest_path)
    has_visuals = any(scene.visual for scene in manifest.scenes)
    if any(is_page(scene.visual) for scene in manifest.scenes):
        stages["capture"] = capture(manifest_path, output_dir=output_dir, config=config)
    if has_visuals:
        stages["render"] = render_video(
            manifest_path, output_dir=output_dir, burn_captions=burn_captions, config=config
        )
    warnings = [
        f"{stage}: {warning}" if stage != "narrate" else warning
        for stage, result in stages.items()
        for warning in result["warnings"]
    ]
    return {
        "output_dir": report["output_dir"],
        "stages": stages,
        "rendered": has_visuals,
        "synthesized_characters": report["cache"]["synthesized_characters"],
        "warnings": warnings,
    }


def templates() -> list[str]:
    folder = resources.files("storyrig").joinpath("templates")
    return sorted(
        p.name.removesuffix(".yaml") for p in folder.iterdir() if p.name.endswith(".yaml")
    )


def new_production(
    production_id: str, *, directory: str | Path | None = None, template: str = "data-story"
) -> Path:
    """Create ``<directory>/production.yaml`` from a packaged template.

    The directory defaults to a new folder named after the ID. An existing
    manifest is never overwritten.
    """
    if not _ID.match(production_id):
        raise ManifestError(
            f"'{production_id}' is not a valid ID. Use letters, digits, hyphens and "
            "underscores, starting with a letter or digit."
        )
    if template not in templates():
        raise ManifestError(f"Unknown template '{template}'. Available: {', '.join(templates())}.")
    folder = Path(directory).expanduser() if directory else Path.cwd() / production_id
    target = folder / MANIFEST_NAME
    if target.exists():
        raise ManifestError(f"{target} already exists; it was not overwritten.")
    source = resources.files("storyrig").joinpath("templates", f"{template}.yaml")
    text = source.read_text(encoding="utf-8").replace("{id}", production_id)
    parse_manifest(yaml.safe_load(text), source=f"template '{template}'")
    folder.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target.resolve()
