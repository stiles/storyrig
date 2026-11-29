"""Storyrig command-line interface. Every command works without an LLM."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated

import typer

import storyrig
from storyrig import audio
from storyrig.approval import approval_conflicts, approve, load_approvals
from storyrig.audio import AudioToolError
from storyrig.build import build, new_production, templates
from storyrig.captions import write_captions
from storyrig.capture import CaptureError, capture
from storyrig.config import ConfigError, load_config, user_config_dir
from storyrig.manifest import ManifestError, load_manifest, manifest_warnings
from storyrig.narration import (
    NarrationError,
    NarrationPlan,
    narrate,
    plan_narration,
    resolve_output_dir,
)
from storyrig.preview import preview
from storyrig.render import RenderError, render_video
from storyrig.timeline import write_timeline

app = typer.Typer(
    help="Narration and timing toolkit for narrated videos and explainers.",
    no_args_is_help=True,
    add_completion=False,
)

ManifestArg = Annotated[Path, typer.Argument(help="Path to the production manifest (YAML).")]
OutputDirOption = Annotated[
    Path | None,
    typer.Option(
        "--output-dir", "-o", help="Output directory [default: output/ beside the manifest]."
    ),
]


_RENDER_ERRORS = (
    ManifestError,
    ConfigError,
    NarrationError,
    AudioToolError,
    CaptureError,
    RenderError,
)


def _fail(message: str) -> None:
    typer.secho(f"Error: {message}", fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


def _warn(messages: list[str]) -> None:
    for message in messages:
        typer.secho(f"Warning: {message}", fg=typer.colors.YELLOW, err=True)


def _echo_plan(plan: NarrationPlan) -> None:
    for item in plan.scenes:
        if item.request is None:
            state = "silent"
        elif item.will_synthesize:
            state = "regenerate" if item.cached else "synthesize"
        else:
            state = "cached"
        count = len(item.request.text) if item.request else 0
        typer.echo(f"  {item.scene.id:<24} {state:<11} {count:>6} chars")
    typer.echo(
        f"{len(plan.to_synthesize)} scene(s) to synthesize, {plan.cache_hits} cached, "
        f"{plan.billable_characters} billable input characters"
    )


def _version(value: bool) -> None:
    if value:
        typer.echo(f"storyrig {storyrig.__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version, is_eager=True, help="Show the version."),
    ] = False,
) -> None:
    pass


@app.command()
def doctor() -> None:
    """Check tools, credentials, configuration and voice presets."""
    problems = 0

    def row(ok: bool | None, label: str, detail: str) -> None:
        mark, color = {
            True: ("ok  ", typer.colors.GREEN),
            False: ("FAIL", typer.colors.RED),
            None: ("warn", typer.colors.YELLOW),
        }[ok]
        typer.echo(f"{typer.style(mark, fg=color)}  {label}: {detail}")

    typer.echo(f"storyrig {storyrig.__version__}")
    row(sys.version_info >= (3, 11), "python", sys.version.split()[0])
    for tool in ("ffmpeg", "ffprobe"):
        found = audio.tool_version(tool)
        if not found:
            problems += 1
        row(bool(found), tool, found or "not found; install FFmpeg (e.g. `brew install ffmpeg`)")

    try:
        config = load_config(Path.cwd())
    except ConfigError as exc:
        row(False, "config", str(exc))
        raise typer.Exit(1) from exc

    has_key = config.api_key("elevenlabs") is not None
    row(
        True if has_key else None,
        "ELEVENLABS_API_KEY",
        "found" if has_key else "not set; needed only to synthesize new audio (see .env.example)",
    )
    config_file = user_config_dir() / "config.yaml"
    row(True, "user config", f"{config_file}{'' if config_file.is_file() else ' (not created)'}")

    cache_dir = config.cache_dir
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        writable = os.access(cache_dir, os.W_OK)
    except OSError:
        writable = False
    if not writable:
        problems += 1
    row(writable, "cache", f"{cache_dir}{'' if writable else ' (not writable)'}")

    if not config.voices:
        row(None, "voices", "no voice presets defined")
    for alias, preset in sorted(config.voices.items()):
        voice_id = preset.get("voice_id")
        row(
            True if voice_id else None,
            f"voice '{alias}'",
            f"{preset.get('provider', 'elevenlabs')} {voice_id}" if voice_id else "no voice_id set",
        )

    if problems:
        raise typer.Exit(1)


@app.command()
def validate(manifest: ManifestArg) -> None:
    """Validate a production manifest without contacting any provider."""
    try:
        loaded, path = load_manifest(manifest)
    except ManifestError as exc:
        _fail(str(exc))
    _warn(manifest_warnings(loaded, path))
    narrated = sum(1 for s in loaded.scenes if s.narration is not None)
    characters = sum(len(s.text_to_speak or "") for s in loaded.scenes)
    typer.echo(
        f"OK: {loaded.id} (schema {loaded.schema_version}), {len(loaded.scenes)} scene(s), "
        f"{narrated} narrated, {characters} spoken characters"
    )


@app.command(name="narrate")
def narrate_command(
    manifest: ManifestArg,
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output-dir", "-o", help="Output directory [default: output/ beside the manifest]."
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Report cache misses and billable characters, then stop. "
            "Makes no synthesis request.",
        ),
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Regenerate every scene, ignoring the cache (paid).")
    ] = False,
    regenerate: Annotated[
        list[str] | None,
        typer.Option(
            "--regenerate",
            metavar="SCENE_ID",
            help="Regenerate one scene, ignoring the cache (paid). Repeatable.",
        ),
    ] = None,
    offline: Annotated[
        bool, typer.Option("--offline", help="Use only cached audio; fail on any cache miss.")
    ] = False,
    replace_approved: Annotated[
        bool,
        typer.Option(
            "--replace-approved",
            help="Allow this run to replace approved takes. Their approval is dropped.",
        ),
    ] = False,
    prune: Annotated[
        bool,
        typer.Option(
            "--prune",
            help="Delete scene files left by scenes no longer in the manifest. "
            "Approved takes are kept.",
        ),
    ] = False,
) -> None:
    """Synthesize narration with timing, one request per scene, using the cache."""
    try:
        if offline and (force or regenerate):
            _fail("--offline cannot be combined with --force or --regenerate.")
        plan = plan_narration(manifest, force=force, regenerate=regenerate)
        _echo_plan(plan)
        if plan.manifest.narration.context == "adjacent":
            typer.echo(
                "Context: adjacent. Editing a scene also re-synthesizes the scenes beside it."
            )
        approvals = load_approvals(resolve_output_dir(plan.manifest_path, output_dir))
        locked = approval_conflicts(plan, approvals)
        if locked and not replace_approved:
            _warn(
                [
                    f"scene '{scene_id}' has an approved take that this run would replace; "
                    "it needs --replace-approved"
                    for scene_id in locked
                ]
            )
        if dry_run:
            _warn(plan.warnings)
            typer.echo("Dry run: no synthesis request was made.")
            return
        report = narrate(
            manifest,
            output_dir=output_dir,
            force=force,
            regenerate=regenerate,
            offline=offline,
            replace_approved=replace_approved,
            prune=prune,
        )
    except (ManifestError, ConfigError, NarrationError, AudioToolError) as exc:
        _fail(str(exc))
    _warn(report["warnings"])
    for name in report["pruned"]:
        typer.echo(f"Deleted {name}")
    typer.echo(
        f"Wrote {len(report['files']) + 1} file(s) to {report['output_dir']} "
        f"({report['total_duration_ms'] / 1000:.2f} s of narration and pauses)"
    )


@app.command(name="approve")
def approve_command(
    manifest: ManifestArg,
    scenes: Annotated[
        list[str] | None,
        typer.Argument(metavar="[SCENE_ID]...", help="Scenes to approve [default: all narrated]."),
    ] = None,
    revoke: Annotated[
        bool, typer.Option("--revoke", help="Remove approvals instead of adding them.")
    ] = False,
    output_dir: OutputDirOption = None,
) -> None:
    """Lock the current takes so a later run cannot replace them silently."""
    try:
        result = approve(manifest, scenes=scenes, revoke=revoke, output_dir=output_dir)
    except (ManifestError, ConfigError, NarrationError) as exc:
        _fail(str(exc))
    verb = "Revoked" if revoke else "Approved"
    changed = ", ".join(result["changed"]) or "nothing new"
    typer.echo(f"{verb}: {changed}. {len(result['approved'])} scene(s) now approved.")


@app.command()
def captions(manifest: ManifestArg, output_dir: OutputDirOption = None) -> None:
    """Write SRT, WebVTT and word-level JSON captions from built narration."""
    try:
        result = write_captions(manifest, output_dir=output_dir)
    except (ManifestError, ConfigError, NarrationError) as exc:
        _fail(str(exc))
    if not result["enabled"]:
        typer.echo("Captions are disabled in the manifest; nothing written.")
        return
    _warn(result["warnings"])
    typer.echo(f"Wrote {result['cues']} caption(s) to {result['output_dir']} (SRT, VTT, JSON)")


@app.command()
def timeline(manifest: ManifestArg, output_dir: OutputDirOption = None) -> None:
    """Write a renderer-neutral timeline.json from built narration."""
    try:
        result = write_timeline(manifest, output_dir=output_dir)
    except (ManifestError, ConfigError, NarrationError) as exc:
        _fail(str(exc))
    _warn(result["warnings"])
    typer.echo(
        f"Wrote timeline.json to {result['output_dir']}: {result['scenes']} scene(s), "
        f"{result['captions']} caption(s), {result['duration_ms'] / 1000:.2f} s, "
        f"{result['duration_frames']} frames"
    )


@app.command(name="render")
def render_command(
    manifest: ManifestArg,
    output_dir: OutputDirOption = None,
    captions: Annotated[
        bool | None,
        typer.Option(
            "--captions/--no-captions",
            help="Burn captions into the picture [default: captions.burn_in in the manifest].",
        ),
    ] = None,
) -> None:
    """Assemble video.mp4 from built narration and the manifest's visuals."""
    try:
        result = render_video(manifest, output_dir=output_dir, burn_captions=captions)
    except _RENDER_ERRORS as exc:
        _fail(str(exc))
    _warn(result["warnings"])
    typer.echo(
        f"Wrote {result['file']}: {result['width']} × {result['height']} at {result['fps']:g} fps, "
        f"{result['frames']} frames, {result['duration_ms'] / 1000:.2f} s, "
        f"{result['scenes']} scene(s), {result['captions_burned_in']} caption(s) burned in. "
        "Checked with FFprobe."
    )


@app.command(name="preview")
def preview_command(
    manifest: ManifestArg,
    platform: Annotated[
        str | None,
        typer.Option(
            "--platform",
            help="Whose interface to draw [default: defaults.platform in the config, or tiktok].",
        ),
    ] = None,
    output_dir: OutputDirOption = None,
) -> None:
    """Show where a platform's interface covers the rendered video."""
    try:
        result = preview(manifest, platform=platform, output_dir=output_dir)
    except _RENDER_ERRORS as exc:
        _fail(str(exc))
    _warn(result["warnings"])
    typer.echo(
        f"Wrote {len(result['frames'])} {result['platform']} preview(s), one per scene. "
        f"Start with {result['contact_sheet']}"
    )


@app.command(name="capture")
def capture_command(
    manifest: ManifestArg,
    scenes: Annotated[
        list[str] | None,
        typer.Argument(metavar="[SCENE_ID]...", help="Scenes to capture [default: all HTML]."),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Capture again even if the clip looks current.")
    ] = False,
    output_dir: OutputDirOption = None,
) -> None:
    """Capture scenes drawn by HTML pages into clips, frame by frame."""
    try:
        result = capture(manifest, scenes=scenes, force=force, output_dir=output_dir)
    except _RENDER_ERRORS as exc:
        _fail(str(exc))
    if not result["captured"] and not result["reused"]:
        typer.echo("No scene in this manifest has an .html visual; nothing to capture.")
        return
    typer.echo(
        f"Captured {len(result['captured'])} scene(s), {result['frames']} frame(s); "
        f"{len(result['reused'])} already current. Clips are in {result['output_dir']}/captures"
    )


@app.command(name="build")
def build_command(
    manifest: ManifestArg,
    output_dir: OutputDirOption = None,
    offline: Annotated[
        bool, typer.Option("--offline", help="Use only cached audio; fail on any cache miss.")
    ] = False,
    captions: Annotated[
        bool | None,
        typer.Option(
            "--captions/--no-captions",
            help="Burn captions into the picture [default: captions.burn_in in the manifest].",
        ),
    ] = None,
) -> None:
    """Run narrate, captions, timeline and render in order. Paid on new text."""
    try:
        _echo_plan(plan_narration(manifest))
        result = build(manifest, output_dir=output_dir, offline=offline, burn_captions=captions)
    except _RENDER_ERRORS as exc:
        _fail(str(exc))
    _warn(result["warnings"])
    stages = result["stages"]
    typer.echo(
        f"Narration: {stages['narrate']['total_duration_ms'] / 1000:.2f} s, "
        f"{result['synthesized_characters']} character(s) synthesized"
    )
    typer.echo(f"Captions: {stages['captions']['cues']} cue(s)")
    typer.echo(f"Timeline: {stages['timeline']['duration_frames']} frames")
    if "capture" in stages:
        typer.echo(
            f"Capture: {len(stages['capture']['captured'])} HTML scene(s) captured, "
            f"{len(stages['capture']['reused'])} reused"
        )
    if result["rendered"]:
        video = stages["render"]
        typer.echo(
            f"Video: {video['file']} ({video['width']} × {video['height']}, "
            f"{video['captions_burned_in']} caption(s) burned in). Checked with FFprobe."
        )
    else:
        typer.echo("Video: skipped, because no scene has a visual.")
    typer.echo(f"Output: {result['output_dir']}")


@app.command()
def new(
    production_id: Annotated[
        str, typer.Argument(metavar="ID", help="ID of the production; also the folder name.")
    ],
    directory: Annotated[
        Path | None,
        typer.Option("--dir", help="Folder to create the manifest in [default: ./ID]."),
    ] = None,
    template: Annotated[
        str, typer.Option("--template", help=f"One of: {', '.join(templates())}.")
    ] = "data-story",
) -> None:
    """Start a production: write a production.yaml to fill in."""
    try:
        path = new_production(production_id, directory=directory, template=template)
    except ManifestError as exc:
        _fail(str(exc))
    typer.echo(f"Wrote {path}")
    typer.echo("Replace the placeholder narration, then run `storyrig validate` on it.")
