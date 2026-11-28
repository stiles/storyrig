"""Validation of provider character alignment.

Timestamps are checked, never invented: a response with missing or
inconsistent timing is rejected rather than patched.
"""

from __future__ import annotations

import math
from typing import Any

from storyrig.providers.base import CharacterAlignment, ProviderResponseError


def parse_alignment(raw: Any, *, label: str = "alignment") -> CharacterAlignment:
    """Build a validated alignment from a provider payload.

    ``raw`` may be a mapping or an object exposing ``characters``,
    ``character_start_times_seconds`` and ``character_end_times_seconds``.
    """
    if raw is None:
        raise ProviderResponseError(f"Provider response has no {label}.")

    def get(name: str) -> Any:
        return raw.get(name) if isinstance(raw, dict) else getattr(raw, name, None)

    chars = get("characters")
    starts = get("character_start_times_seconds")
    ends = get("character_end_times_seconds")
    for name, value in (("characters", chars), ("start times", starts), ("end times", ends)):
        if not isinstance(value, (list, tuple)):
            raise ProviderResponseError(f"Provider {label} is missing {name}.")
    alignment = CharacterAlignment(tuple(chars), tuple(starts), tuple(ends))
    validate_alignment(alignment, label=label)
    return alignment


def validate_alignment(alignment: CharacterAlignment, *, label: str = "alignment") -> None:
    """Check lengths, value types and ordering. Raises ProviderResponseError."""
    n = len(alignment.characters)
    if n == 0:
        raise ProviderResponseError(f"Provider {label} is empty.")
    if len(alignment.start_s) != n or len(alignment.end_s) != n:
        raise ProviderResponseError(
            f"Provider {label} arrays differ in length: {n} characters, "
            f"{len(alignment.start_s)} start times, {len(alignment.end_s)} end times."
        )
    previous_start = 0.0
    for i, (char, start, end) in enumerate(
        zip(alignment.characters, alignment.start_s, alignment.end_s, strict=True)
    ):
        if not isinstance(char, str):
            raise ProviderResponseError(f"Provider {label} character {i} is not text.")
        for value in (start, end):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ProviderResponseError(f"Provider {label} time at index {i} is not a number.")
            if not math.isfinite(value) or value < 0:
                raise ProviderResponseError(
                    f"Provider {label} time at index {i} is negative or not finite."
                )
        if end < start:
            raise ProviderResponseError(f"Provider {label} character {i} ends before it starts.")
        if start < previous_start:
            raise ProviderResponseError(f"Provider {label} start times go backwards at index {i}.")
        previous_start = start


def alignment_warnings(
    alignment: CharacterAlignment, *, text: str, duration_ms: int, tolerance_ms: int = 250
) -> list[str]:
    """Non-fatal checks made once the real audio duration is known."""
    warnings: list[str] = []
    if "".join(alignment.characters) != text:
        warnings.append("alignment characters do not match the spoken text exactly")
    last_end_ms = round(max(alignment.end_s) * 1000)
    if last_end_ms > duration_ms + tolerance_ms:
        warnings.append(
            f"alignment ends at {last_end_ms} ms, after the audio ends at {duration_ms} ms"
        )
    return warnings
