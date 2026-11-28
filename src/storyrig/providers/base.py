"""Provider-neutral synthesis types.

A provider accepts a :class:`SynthesisRequest` and returns a
:class:`SynthesisResult` containing audio bytes plus character-level timing.
Nothing in this module knows about any particular speech service.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ProviderError(Exception):
    """A synthesis request failed."""


class ProviderAuthError(ProviderError):
    """Credentials are missing, invalid or lack permission."""


class ProviderRequestError(ProviderError):
    """The provider rejected the request (bad voice, model or parameters)."""


class ProviderResponseError(ProviderError):
    """The provider answered, but the response was malformed or incomplete."""


class AmbiguousProviderError(ProviderError):
    """The request may or may not have been processed and billed.

    Raised instead of retrying, so a paid request is never repeated blindly.
    """


@dataclass(frozen=True)
class CharacterAlignment:
    """Character-level timing exactly as returned by the provider (seconds)."""

    characters: tuple[str, ...]
    start_s: tuple[float, ...]
    end_s: tuple[float, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "characters": list(self.characters),
            "start_s": list(self.start_s),
            "end_s": list(self.end_s),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CharacterAlignment:
        return cls(
            characters=tuple(data["characters"]),
            start_s=tuple(data["start_s"]),
            end_s=tuple(data["end_s"]),
        )


@dataclass(frozen=True)
class SynthesisRequest:
    """Everything that can change the synthesized audio. Contains no secrets."""

    provider: str
    model: str
    voice_id: str
    text: str
    output_format: str
    settings: dict[str, Any] = field(default_factory=dict)
    language_code: str | None = None
    seed: int | None = None
    # Each item: {"id": ..., "version_id": ...}
    pronunciation_dictionaries: tuple[dict[str, str | None], ...] = ()
    # Text of the neighbouring scenes, given to the provider as context so
    # separately synthesized scenes sound like one read. Never spoken.
    previous_text: str | None = None
    next_text: str | None = None

    def cache_payload(self) -> dict[str, Any]:
        """Canonical, secret-free description used for the cache key."""
        payload: dict[str, Any] = {
            "provider": self.provider,
            "model": self.model,
            "voice_id": self.voice_id,
            "text": self.text,
            "output_format": self.output_format,
            "settings": dict(self.settings),
            "language_code": self.language_code,
            "seed": self.seed,
            "pronunciation_dictionaries": [dict(d) for d in self.pronunciation_dictionaries],
        }
        # Context keys are added only when set, so requests without context
        # keep the cache keys they had before context existed.
        if self.previous_text is not None:
            payload["previous_text"] = self.previous_text
        if self.next_text is not None:
            payload["next_text"] = self.next_text
        return payload


@dataclass(frozen=True)
class SynthesisResult:
    audio: bytes
    alignment: CharacterAlignment
    normalized_alignment: CharacterAlignment | None = None
    # Provider-reported usage (request ID, billed characters) when available.
    usage: dict[str, Any] = field(default_factory=dict)


class Provider(Protocol):
    name: str

    def synthesize(self, request: SynthesisRequest) -> SynthesisResult: ...
