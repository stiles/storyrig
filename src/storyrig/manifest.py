"""Versioned production manifest: the contract between agent, CLI and project."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SUPPORTED_SCHEMA_VERSIONS = (1,)
_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]*$"


class ManifestError(Exception):
    """The manifest is missing, unreadable or invalid."""


class _Model(BaseModel):
    # Unknown keys are rejected so typos do not pass silently.
    model_config = ConfigDict(extra="forbid")


Fit = Literal["contain", "cover"]


class Video(_Model):
    width: int = Field(default=1080, gt=0)
    height: int = Field(default=1920, gt=0)
    fps: float = Field(default=30, gt=0)
    # How `storyrig render` places a visual whose shape differs from the frame:
    # `contain` pads it, `cover` crops it to fill. Nothing is ever stretched.
    fit: Fit = "contain"
    # Padding color for `contain`, as #RRGGBB.
    background: str = Field(default="#000000", pattern=r"^#[0-9A-Fa-f]{6}$")


class PronunciationDictionary(_Model):
    id: str = Field(min_length=1)
    version_id: str | None = None


class Narration(_Model):
    provider: str = "elevenlabs"
    # A preset alias (see `storyrig doctor`), resolved to a provider voice ID.
    voice: str | None = None
    # An explicit provider voice ID. Overrides the preset's voice ID.
    voice_id: str | None = None
    model: str | None = None
    output_format: str | None = None
    language_code: str | None = None
    seed: int | None = Field(default=None, ge=0)
    settings: dict[str, Any] = Field(default_factory=dict)
    pronunciation_dictionaries: list[PronunciationDictionary] = Field(default_factory=list)
    # `adjacent` gives the provider the text of the narrated scenes before and
    # after each scene, so separate takes sound like one continuous read.
    context: Literal["none", "adjacent"] = "none"


class Captions(_Model):
    enabled: bool = True
    preset: str | None = None
    # Optional overrides of the preset.
    max_line_chars: int | None = Field(default=None, gt=0)
    max_lines: int | None = Field(default=None, gt=0)
    # Draw captions into the picture when `storyrig render` runs.
    burn_in: bool = False
    # Optional overrides of the preset's burn-in look: type size in pixels, and
    # the center of the caption block as a fraction of frame height from the top.
    font_size: int | None = Field(default=None, gt=0)
    position: float | None = Field(default=None, ge=0, le=1)


class Scene(_Model):
    id: str = Field(pattern=_ID_PATTERN)
    # The approved script text for this scene.
    narration: str | None = None
    # Optional text sent to the speech provider instead of `narration`,
    # for pronunciation fixes ("Feel Like LA dot com").
    spoken_text: str | None = None
    # Optional caption text when the written form differs from the spoken form.
    display_text: str | None = None
    visual: str | None = None
    # JSON file handed to an HTML visual's setup() as `data`.
    data: str | None = None
    # Overrides video.fit for this scene.
    fit: Fit | None = None
    pause_after_s: float = Field(default=0, ge=0)
    # Required for silent scenes (no narration); not allowed otherwise.
    duration_s: float | None = Field(default=None, gt=0)
    # Editorial material that is never spoken.
    notes: str | None = None
    sources: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_narration_or_duration(self) -> Scene:
        for name in ("narration", "spoken_text", "display_text"):
            value = getattr(self, name)
            if value is not None and not value.strip():
                raise ValueError(f"{name} must not be blank; omit it instead")
        if self.narration is None:
            if self.spoken_text is not None:
                raise ValueError("spoken_text requires narration")
            if self.duration_s is None:
                raise ValueError("a scene without narration needs duration_s")
        if self.data is not None and Path(self.visual or "").suffix.lower() not in (
            ".html",
            ".htm",
        ):
            raise ValueError("data is only for a scene whose visual is an .html page")
        if self.narration is not None and self.duration_s is not None:
            raise ValueError(
                "duration_s is only for silent scenes; narrated scenes are timed by their audio"
            )
        return self

    @property
    def text_to_speak(self) -> str | None:
        """Exact text sent to the provider, or None for a silent scene."""
        return self.spoken_text if self.spoken_text is not None else self.narration


class Manifest(_Model):
    schema_version: int
    id: str = Field(pattern=_ID_PATTERN)
    project: str | None = None
    video: Video = Field(default_factory=Video)
    narration: Narration = Field(default_factory=Narration)
    captions: Captions = Field(default_factory=Captions)
    scenes: list[Scene] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> Manifest:
        if self.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
            supported = ", ".join(str(v) for v in SUPPORTED_SCHEMA_VERSIONS)
            raise ValueError(
                f"unknown schema_version {self.schema_version}; this Storyrig supports {supported}"
            )
        seen: set[str] = set()
        duplicates = sorted({s.id for s in self.scenes if s.id in seen or seen.add(s.id)})
        if duplicates:
            raise ValueError(f"duplicate scene id(s): {', '.join(duplicates)}")
        return self


def _format_validation_error(exc: ValidationError) -> str:
    lines = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "manifest"
        message = error["msg"].removeprefix("Value error, ")
        lines.append(f"  {location}: {message}")
    return "\n".join(lines)


def parse_manifest(data: Any, *, source: str = "manifest") -> Manifest:
    if not isinstance(data, dict):
        raise ManifestError(f"{source}: expected a YAML mapping at the top level.")
    try:
        return Manifest.model_validate(data)
    except ValidationError as exc:
        raise ManifestError(f"{source} is invalid:\n{_format_validation_error(exc)}") from exc


def load_manifest(path: str | Path) -> tuple[Manifest, Path]:
    """Load and validate a manifest. Returns it with its resolved file path.

    Paths inside the manifest resolve relative to the manifest's directory,
    never the shell working directory.
    """
    manifest_path = Path(path).expanduser().resolve()
    try:
        text = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(f"Cannot read manifest {manifest_path}: {exc.strerror}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ManifestError(f"{manifest_path} is not valid YAML: {exc}") from exc
    return parse_manifest(data, source=str(manifest_path)), manifest_path


def manifest_warnings(manifest: Manifest, manifest_path: Path) -> list[str]:
    """Non-fatal problems worth showing a human, such as missing visuals."""
    warnings = []
    base = manifest_path.parent
    for scene in manifest.scenes:
        if scene.visual and not (base / scene.visual).exists():
            warnings.append(f"scene '{scene.id}': visual not found: {scene.visual}")
    return warnings
