"""Scene-by-scene narration: plan, synthesize through the cache and export.

One provider request is made per narrated scene, so editing one scene never
re-bills the others.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import storyrig
from storyrig import audio
from storyrig.alignment import alignment_warnings
from storyrig.cache import Cache, audio_extension, cache_key
from storyrig.config import Config, load_config
from storyrig.manifest import Manifest, Scene, load_manifest, manifest_warnings
from storyrig.providers.base import Provider, ProviderError, SynthesisRequest

NARRATION_SCHEMA_VERSION = 1
BUILD_REPORT_SCHEMA_VERSION = 1


class NarrationError(Exception):
    """Narration could not be planned or completed."""


@dataclass
class ScenePlan:
    scene: Scene
    request: SynthesisRequest | None  # None for a silent scene
    key: str | None
    cached: bool
    will_synthesize: bool

    @property
    def billable_characters(self) -> int:
        return len(self.request.text) if self.request and self.will_synthesize else 0


@dataclass
class NarrationPlan:
    manifest: Manifest
    manifest_path: Path
    config: Config
    scenes: list[ScenePlan]
    warnings: list[str] = field(default_factory=list)

    @property
    def to_synthesize(self) -> list[ScenePlan]:
        return [s for s in self.scenes if s.will_synthesize]

    @property
    def cache_hits(self) -> int:
        return sum(1 for s in self.scenes if s.request and not s.will_synthesize)

    @property
    def billable_characters(self) -> int:
        return sum(s.billable_characters for s in self.scenes)


def resolve_request(manifest: Manifest, scene: Scene, config: Config) -> SynthesisRequest | None:
    """Combine manifest, presets and defaults into one provider request."""
    text = scene.text_to_speak
    if text is None:
        return None
    narration = manifest.narration
    preset: dict[str, Any] = {}
    if narration.voice is not None:
        if narration.voice in config.voices:
            preset = config.voices[narration.voice]
        elif narration.voice_id is None:
            known = ", ".join(sorted(config.voices)) or "none defined"
            raise NarrationError(
                f"Unknown voice '{narration.voice}'. Known voice presets: {known}. Add it under "
                "`voices:` in your Storyrig config, or set narration.voice_id in the manifest."
            )
    voice_id = narration.voice_id or preset.get("voice_id")
    if not voice_id:
        target = f"voice preset '{narration.voice}'" if narration.voice else "the manifest"
        raise NarrationError(
            f"No voice ID for {target}. Set `voice_id` for the preset in your Storyrig config "
            "or set narration.voice_id in the manifest."
        )
    preset_provider = preset.get("provider")
    if preset_provider and preset_provider != narration.provider:
        raise NarrationError(
            f"Voice preset '{narration.voice}' is for provider '{preset_provider}', but the "
            f"manifest uses '{narration.provider}'."
        )
    model = narration.model or preset.get("model") or config.defaults.get("model")
    output_format = (
        narration.output_format
        or preset.get("output_format")
        or config.defaults.get("output_format")
    )
    if not model or not output_format:
        raise NarrationError("No model or output format configured for narration.")
    return SynthesisRequest(
        provider=narration.provider,
        model=str(model),
        voice_id=str(voice_id),
        text=text,
        output_format=str(output_format),
        settings={**(preset.get("settings") or {}), **narration.settings},
        language_code=narration.language_code or preset.get("language_code"),
        seed=narration.seed,
        pronunciation_dictionaries=tuple(
            {"id": d.id, "version_id": d.version_id} for d in narration.pronunciation_dictionaries
        ),
    )


def plan_narration(
    manifest_path: str | Path,
    *,
    force: bool = False,
    regenerate: list[str] | None = None,
    config: Config | None = None,
) -> NarrationPlan:
    """Work out what would be synthesized. Makes no provider request."""
    manifest, path = load_manifest(manifest_path)
    config = config or load_config(path.parent)
    regenerate_ids = set(regenerate or [])
    unknown = regenerate_ids - {s.id for s in manifest.scenes}
    if unknown:
        raise NarrationError(f"Cannot regenerate unknown scene(s): {', '.join(sorted(unknown))}")

    cache = Cache(config.cache_dir)
    scenes = []
    for scene in manifest.scenes:
        request = resolve_request(manifest, scene, config)
        if request is None:
            scenes.append(ScenePlan(scene, None, None, cached=False, will_synthesize=False))
            continue
        cached = cache.get(request) is not None
        forced = force or scene.id in regenerate_ids
        scenes.append(
            ScenePlan(
                scene, request, cache_key(request), cached, will_synthesize=forced or not cached
            )
        )
    return NarrationPlan(manifest, path, config, scenes, manifest_warnings(manifest, path))


def default_provider(name: str, config: Config) -> Provider:
    if name == "elevenlabs":
        from storyrig.providers.elevenlabs import ElevenLabsProvider

        return ElevenLabsProvider(api_key=config.api_key("elevenlabs"))
    raise NarrationError(f"Unsupported narration provider '{name}'. Supported: elevenlabs.")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_atomic(path: Path, data: bytes) -> str:
    """Write a file atomically. Returns 'created', 'replaced' or 'unchanged'."""
    if path.exists():
        if path.read_bytes() == data:
            return "unchanged"
        status = "replaced"
    else:
        status = "created"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return status


def _json_bytes(data: Any) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def narrate(
    manifest_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    force: bool = False,
    regenerate: list[str] | None = None,
    offline: bool = False,
    provider: Provider | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Synthesize narration for every scene and write the output files.

    Returns the build report (also written to ``build-report.json``).
    Cached scenes are reused without a provider request. ``force`` regenerates
    every scene and ``regenerate`` names specific scene IDs; both are paid.
    """
    plan = plan_narration(manifest_path, force=force, regenerate=regenerate, config=config)
    manifest, path, config = plan.manifest, plan.manifest_path, plan.config
    pending = plan.to_synthesize

    if offline and pending:
        ids = ", ".join(s.scene.id for s in pending)
        reason = "not cached or marked for regeneration"
        raise NarrationError(
            f"Offline mode: {len(pending)} scene(s) need synthesis ({reason}): {ids}. "
            "Run without --offline to generate them."
        )
    if pending and provider is None:
        try:
            provider = default_provider(manifest.narration.provider, config)
        except ProviderError as exc:
            raise NarrationError(str(exc)) from exc

    out = Path(output_dir).expanduser().resolve() if output_dir else path.parent / "output"
    scenes_dir = out / "scenes"
    cache = Cache(config.cache_dir)
    warnings = list(plan.warnings)
    files: dict[str, str] = {}
    scene_records: list[dict[str, Any]] = []
    report_scenes: list[dict[str, Any]] = []
    usage: list[dict[str, Any]] = []
    cursor_ms = 0

    for item in plan.scenes:
        scene = item.scene
        pause_ms = round(scene.pause_after_s * 1000)
        if item.request is None:
            length_ms = round((scene.duration_s or 0) * 1000)
            scene_records.append(
                {
                    "id": scene.id,
                    "kind": "silent",
                    "start_ms": cursor_ms,
                    "duration_ms": length_ms,
                    "pause_after_ms": pause_ms,
                }
            )
            cursor_ms += length_ms + pause_ms
            continue

        request = item.request
        entry = None if item.will_synthesize else cache.get(request)
        cache_hit = entry is not None
        if entry is None:
            assert provider is not None
            try:
                result = provider.synthesize(request)
            except ProviderError as exc:
                done = [r["id"] for r in report_scenes]
                kept = f" Scenes already finished are cached: {', '.join(done)}." if done else ""
                raise NarrationError(f"Scene '{scene.id}': {exc}{kept}") from exc
            entry = cache.put(request, result)
            if result.usage:
                usage.append({"scene": scene.id, **result.usage})

        result = entry.result
        extension = audio_extension(request.output_format)
        audio_rel = f"scenes/{scene.id}.{extension}"
        alignment_rel = f"scenes/{scene.id}.alignment.json"
        length_ms = audio.duration_ms(entry.audio_path, request.output_format)
        for warning in alignment_warnings(
            result.alignment, text=request.text, duration_ms=length_ms
        ):
            warnings.append(f"scene '{scene.id}': {warning}")

        files[audio_rel] = _write_atomic(out / audio_rel, result.audio)
        files[alignment_rel] = _write_atomic(
            out / alignment_rel,
            _json_bytes(
                {
                    "scene": scene.id,
                    "text": request.text,
                    "cache_key": entry.key,
                    "units": "seconds",
                    "alignment": result.alignment.to_dict(),
                    "normalized_alignment": (
                        result.normalized_alignment.to_dict()
                        if result.normalized_alignment
                        else None
                    ),
                }
            ),
        )
        record: dict[str, Any] = {
            "id": scene.id,
            "kind": "narrated",
            "text": scene.narration,
            "spoken_text": request.text,
            "display_text": scene.display_text,
            "audio": audio_rel,
            "alignment": alignment_rel,
            "start_ms": cursor_ms,
            "duration_ms": length_ms,
            "pause_after_ms": pause_ms,
            "cache_key": entry.key,
        }
        scene_records.append(record)
        report_scenes.append(
            {
                "id": scene.id,
                "cache_hit": cache_hit,
                "characters": len(request.text),
                "duration_ms": length_ms,
                "audio_sha256": _sha256(result.audio),
            }
        )
        cursor_ms += length_ms + pause_ms

    first = next((s.request for s in plan.scenes if s.request), None)
    narration_doc = {
        "schema_version": NARRATION_SCHEMA_VERSION,
        "id": manifest.id,
        "project": manifest.project,
        "total_duration_ms": cursor_ms,
        "scenes": scene_records,
    }
    files["narration.json"] = _write_atomic(out / "narration.json", _json_bytes(narration_doc))

    if scenes_dir.is_dir():
        expected = {Path(name).name for name in files if name.startswith("scenes/")}
        for stray in sorted(p.name for p in scenes_dir.iterdir() if p.name not in expected):
            warnings.append(f"output file scenes/{stray} is not part of this manifest")
    for name, status in files.items():
        if status == "replaced":
            warnings.append(f"replaced existing output {name}")

    synthesized = [r for r in report_scenes if not r["cache_hit"]]
    report = {
        "schema_version": BUILD_REPORT_SCHEMA_VERSION,
        "stage": "narrate",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "storyrig_version": storyrig.__version__,
        "manifest": {
            "path": str(path),
            "schema_version": manifest.schema_version,
            "id": manifest.id,
            "sha256": _sha256(path.read_bytes()),
        },
        "narration": {
            "provider": first.provider if first else manifest.narration.provider,
            "model": first.model if first else None,
            "voice": manifest.narration.voice,
            "voice_id": first.voice_id if first else None,
            "output_format": first.output_format if first else None,
            "settings": first.settings if first else {},
        },
        "cache": {
            "hits": len(report_scenes) - len(synthesized),
            "misses": len(synthesized),
            "synthesized_characters": sum(r["characters"] for r in synthesized),
        },
        "total_duration_ms": cursor_ms,
        "scenes": report_scenes,
        "usage": usage,
        "warnings": warnings,
        "output_dir": str(out),
        "files": files,
    }
    _write_atomic(out / "build-report.json", _json_bytes(report))
    return report
