"""Scene-by-scene narration: plan, synthesize through the cache and export.

One provider request is made per narrated scene, so editing one scene never
re-bills the others. With ``narration.context: adjacent`` each request also
carries its neighbours' text, so an edit re-synthesizes the neighbours too.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import storyrig
from storyrig import audio
from storyrig.alignment import alignment_warnings, validate_alignment
from storyrig.cache import Cache, audio_extension, cache_key
from storyrig.config import Config, load_config
from storyrig.manifest import Manifest, Scene, load_manifest, manifest_warnings
from storyrig.providers.base import (
    CharacterAlignment,
    Provider,
    ProviderError,
    SynthesisRequest,
)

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


def scene_context(manifest: Manifest, scene: Scene) -> tuple[str | None, str | None]:
    """Spoken text of the nearest narrated scenes before and after ``scene``.

    Silent scenes are skipped. Returns ``(None, None)`` unless the manifest
    asks for adjacent context.
    """
    if manifest.narration.context != "adjacent":
        return None, None
    spoken = [(s.id, s.text_to_speak) for s in manifest.scenes if s.text_to_speak is not None]
    index = next(i for i, (scene_id, _) in enumerate(spoken) if scene_id == scene.id)
    previous_text = spoken[index - 1][1] if index > 0 else None
    next_text = spoken[index + 1][1] if index + 1 < len(spoken) else None
    return previous_text, next_text


def resolve_request(manifest: Manifest, scene: Scene, config: Config) -> SynthesisRequest | None:
    """Combine manifest, presets and defaults into one provider request."""
    text = scene.text_to_speak
    if text is None:
        return None
    previous_text, next_text = scene_context(manifest, scene)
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
        previous_text=previous_text,
        next_text=next_text,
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
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return status


def _json_bytes(data: Any) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def resolve_output_dir(manifest_path: Path, output_dir: str | Path | None) -> Path:
    if output_dir:
        return Path(output_dir).expanduser().resolve()
    return manifest_path.parent / "output"


# Files written by later stages, which go stale when the narration changes.
_DOWNSTREAM = {
    "captions.srt": "captions",
    "captions.vtt": "captions",
    "captions.json": "captions",
    "timeline.json": "timeline",
}


def narrate(
    manifest_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    force: bool = False,
    regenerate: list[str] | None = None,
    offline: bool = False,
    replace_approved: bool = False,
    prune: bool = False,
    provider: Provider | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Synthesize narration for every scene, assemble it and write the outputs.

    Returns the build report (also written to ``build-report.json``).
    Cached scenes are reused without a provider request. ``force`` regenerates
    every scene and ``regenerate`` names specific scene IDs; both are paid.
    A run that would replace an approved take (see ``storyrig.approval``) is
    refused unless ``replace_approved`` is set, which also drops the approval.
    ``prune`` deletes scene files left behind by scenes no longer in the
    manifest, except those of approved takes.

    Timing is counted in audio samples of the decoded PCM and converted to
    milliseconds from the running total, so rounding never accumulates.
    """
    from storyrig.approval import approval_conflicts, load_approvals, save_approvals

    plan = plan_narration(manifest_path, force=force, regenerate=regenerate, config=config)
    manifest, path, config = plan.manifest, plan.manifest_path, plan.config
    pending = plan.to_synthesize

    out = resolve_output_dir(path, output_dir)
    approvals = load_approvals(out)
    conflicts = approval_conflicts(plan, approvals)
    if conflicts and not replace_approved:
        raise NarrationError(
            f"This run would replace the approved take of: {', '.join(conflicts)}. "
            "Undo the change to keep it, or pass --replace-approved to replace it and "
            "drop its approval."
        )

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

    first = next((s.request for s in plan.scenes if s.request), None)
    output_format = first.output_format if first else config.defaults.get("output_format")
    rate = audio.format_sample_rate(str(output_format or "mp3_44100_128"))

    def to_ms(samples: int) -> int:
        return (samples * 1000 + rate // 2) // rate

    scenes_dir = out / "scenes"
    cache = Cache(config.cache_dir)
    warnings = list(plan.warnings)
    files: dict[str, str] = {}
    scene_records: list[dict[str, Any]] = []
    report_scenes: list[dict[str, Any]] = []
    usage: list[dict[str, Any]] = []
    master = bytearray()
    cursor = 0  # samples

    for item in plan.scenes:
        scene = item.scene
        pause = round(scene.pause_after_s * rate)
        record: dict[str, Any]
        if item.request is None:
            length = round((scene.duration_s or 0) * rate)
            pcm = bytes(2 * length)
            record = {"id": scene.id, "kind": "silent"}
        else:
            request = item.request
            entry = None if item.will_synthesize else cache.get(request)
            cache_hit = entry is not None
            if entry is None:
                assert provider is not None
                try:
                    result = provider.synthesize(request)
                except ProviderError as exc:
                    done = [r["id"] for r in report_scenes]
                    kept = (
                        f" Scenes already finished are cached: {', '.join(done)}." if done else ""
                    )
                    raise NarrationError(f"Scene '{scene.id}': {exc}{kept}") from exc
                entry = cache.put(request, result)
                if result.usage:
                    usage.append({"scene": scene.id, **result.usage})

            result = entry.result
            pcm = audio.decode_pcm(entry.audio_path, request.output_format)
            length = len(pcm) // 2
            audio_rel = f"scenes/{scene.id}.{audio_extension(request.output_format)}"
            alignment_rel = f"scenes/{scene.id}.alignment.json"
            for warning in alignment_warnings(
                result.alignment, text=request.text, duration_ms=to_ms(length)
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
            record = {
                "id": scene.id,
                "kind": "narrated",
                "text": scene.narration,
                "spoken_text": request.text,
                "display_text": scene.display_text,
                "audio": audio_rel,
                "alignment": alignment_rel,
                "cache_key": entry.key,
            }
            report_scenes.append(
                {
                    "id": scene.id,
                    "cache_hit": cache_hit,
                    "characters": len(request.text),
                    "duration_ms": to_ms(length),
                    "audio_sha256": _sha256(result.audio),
                }
            )

        # Offsets come from the running sample count, never from summed durations.
        start_ms, end_ms = to_ms(cursor), to_ms(cursor + length)
        cursor += length + pause
        record.update(
            {
                "start_ms": start_ms,
                "end_ms": end_ms,
                "duration_ms": end_ms - start_ms,
                "pause_after_ms": to_ms(cursor) - end_ms,
                "visual": scene.visual,
            }
        )
        scene_records.append(record)
        master += pcm
        master += bytes(2 * pause)

    total_ms = to_ms(cursor)
    files["narration.wav"] = _write_atomic(
        out / "narration.wav", audio.wav_bytes(bytes(master), rate)
    )
    files["narration.mp3"] = _write_atomic(
        out / "narration.mp3", audio.encode_mp3(out / "narration.wav")
    )
    narration_doc = {
        "schema_version": NARRATION_SCHEMA_VERSION,
        "id": manifest.id,
        "project": manifest.project,
        "manifest_sha256": _sha256(path.read_bytes()),
        "audio": {
            "file": "narration.mp3",
            "master": "narration.wav",
            "sample_rate": rate,
            "channels": 1,
            "duration_ms": total_ms,
        },
        "total_duration_ms": total_ms,
        "scenes": scene_records,
    }
    files["narration.json"] = _write_atomic(out / "narration.json", _json_bytes(narration_doc))

    pruned: list[str] = []
    if scenes_dir.is_dir():
        expected = {Path(name).name for name in files if name.startswith("scenes/")}
        kept = {name for entry in approvals.values() for name in entry.get("files", [])}
        for stray in sorted(p for p in scenes_dir.iterdir() if p.name not in expected):
            name = f"scenes/{stray.name}"
            if prune and stray.is_file() and name not in kept:
                stray.unlink()
                pruned.append(name)
            elif prune and name in kept:
                warnings.append(f"kept {name}: it belongs to an approved take")
            else:
                warnings.append(f"output file {name} is not part of this manifest")
    for scene_id in conflicts:
        del approvals[scene_id]
        warnings.append(
            f"scene '{scene_id}': approved take replaced; its approval was dropped. "
            "Run `storyrig approve` once the new take is reviewed"
        )
    if conflicts:
        save_approvals(out, approvals)
    scene_ids = {s.id for s in manifest.scenes}
    for scene_id in sorted(set(approvals) - scene_ids):
        warnings.append(f"approved scene '{scene_id}' is no longer in the manifest")
    for name, status in files.items():
        if status == "replaced" and name != "narration.json":
            warnings.append(f"replaced existing output {name}")
    if files["narration.json"] == "replaced":
        stale = sorted({stage for name, stage in _DOWNSTREAM.items() if (out / name).exists()})
        for stage in stale:
            warnings.append(f"{stage} output may be out of date; run `storyrig {stage}` again")

    synthesized = [r for r in report_scenes if not r["cache_hit"]]
    report = {
        "schema_version": BUILD_REPORT_SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "storyrig_version": storyrig.__version__,
        "manifest": {
            "path": str(path),
            "schema_version": manifest.schema_version,
            "id": manifest.id,
            "sha256": narration_doc["manifest_sha256"],
        },
        "narration": {
            "provider": first.provider if first else manifest.narration.provider,
            "model": first.model if first else None,
            "voice": manifest.narration.voice,
            "voice_id": first.voice_id if first else None,
            "output_format": first.output_format if first else None,
            "settings": first.settings if first else {},
            "context": manifest.narration.context,
        },
        "cache": {
            "hits": len(report_scenes) - len(synthesized),
            "misses": len(synthesized),
            "synthesized_characters": sum(r["characters"] for r in synthesized),
        },
        "total_duration_ms": total_ms,
        "scenes": report_scenes,
        "approved": sorted(set(approvals) & scene_ids),
        "usage": usage,
        "warnings": warnings,
        "output_dir": str(out),
        "files": files,
        "pruned": pruned,
        "stages": {},
    }
    _write_atomic(out / "build-report.json", _json_bytes(report))
    return report


@dataclass
class NarrationOutputs:
    """A finished narration build, loaded back from the output directory."""

    manifest: Manifest
    manifest_path: Path
    config: Config
    output_dir: Path
    document: dict[str, Any]
    alignments: dict[str, CharacterAlignment]


def load_narration(
    manifest_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    config: Config | None = None,
) -> NarrationOutputs:
    """Load the outputs of ``narrate`` for later stages. Makes no request.

    Fails if narration has not been built, or if the manifest has changed
    since, so captions and timelines are never derived from stale audio.
    """
    manifest, path = load_manifest(manifest_path)
    config = config or load_config(path.parent)
    out = resolve_output_dir(path, output_dir)
    rerun = "Run `storyrig narrate` first (cached scenes cost nothing)."
    try:
        document = json.loads((out / "narration.json").read_text(encoding="utf-8"))
    except OSError as exc:
        raise NarrationError(f"No narration found in {out}. {rerun}") from exc
    except ValueError as exc:
        raise NarrationError(f"{out / 'narration.json'} is not valid JSON. {rerun}") from exc
    if document.get("schema_version") != NARRATION_SCHEMA_VERSION or "audio" not in document:
        raise NarrationError(f"{out / 'narration.json'} is from another Storyrig version. {rerun}")
    if document.get("manifest_sha256") != _sha256(path.read_bytes()):
        raise NarrationError(f"The manifest has changed since narration was built. {rerun}")

    alignments: dict[str, CharacterAlignment] = {}
    for scene in document["scenes"]:
        if scene["kind"] != "narrated":
            continue
        try:
            data = json.loads((out / scene["alignment"]).read_text(encoding="utf-8"))
            if data["cache_key"] != scene["cache_key"]:
                raise KeyError("cache_key")
            alignment = CharacterAlignment.from_dict(data["alignment"])
            validate_alignment(alignment)
        except (OSError, ValueError, KeyError, TypeError, ProviderError) as exc:
            raise NarrationError(
                f"Alignment for scene '{scene['id']}' is missing or damaged. {rerun}"
            ) from exc
        alignments[scene["id"]] = alignment
    return NarrationOutputs(manifest, path, config, out, document, alignments)


def record_stage(output_dir: Path, stage: str, files: dict[str, str], warnings: list[str]) -> None:
    """Add a later stage's files and warnings to the existing build report."""
    report_path = output_dir / "build-report.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    report.setdefault("stages", {})[stage] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "files": files,
        "warnings": warnings,
    }
    _write_atomic(report_path, _json_bytes(report))
