"""Content-addressed cache for synthesized audio and its alignment.

The key is a hash of everything that affects synthesis. Entries are written
atomically, verified on every read and never evicted automatically.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from storyrig.alignment import validate_alignment
from storyrig.providers.base import (
    CharacterAlignment,
    ProviderResponseError,
    SynthesisRequest,
    SynthesisResult,
)

CACHE_SCHEMA_VERSION = 1


def cache_key(request: SynthesisRequest) -> str:
    payload = {"cache_schema_version": CACHE_SCHEMA_VERSION, "request": request.cache_payload()}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def audio_extension(output_format: str) -> str:
    codec = output_format.split("_", 1)[0]
    return {"mp3": "mp3", "wav": "wav", "opus": "opus", "pcm": "pcm"}.get(codec, codec)


@dataclass(frozen=True)
class CacheEntry:
    key: str
    audio_path: Path
    result: SynthesisResult
    created_at: str


class Cache:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _entry_dir(self, key: str) -> Path:
        return self.root / f"v{CACHE_SCHEMA_VERSION}" / key[:2] / key

    def get(self, request: SynthesisRequest) -> CacheEntry | None:
        """Return a verified entry, or None on a miss or a damaged entry."""
        key = cache_key(request)
        entry_dir = self._entry_dir(key)
        try:
            meta = json.loads((entry_dir / "entry.json").read_text(encoding="utf-8"))
            if meta["cache_schema_version"] != CACHE_SCHEMA_VERSION or meta["key"] != key:
                return None
            audio_path = entry_dir / meta["audio_file"]
            audio = audio_path.read_bytes()
            if hashlib.sha256(audio).hexdigest() != meta["audio_sha256"]:
                return None
            alignment = CharacterAlignment.from_dict(meta["alignment"])
            validate_alignment(alignment)
            normalized = None
            if meta.get("normalized_alignment") is not None:
                normalized = CharacterAlignment.from_dict(meta["normalized_alignment"])
                validate_alignment(normalized)
        except (OSError, ValueError, KeyError, TypeError, ProviderResponseError):
            return None
        result = SynthesisResult(
            audio=audio,
            alignment=alignment,
            normalized_alignment=normalized,
            usage=meta.get("usage") or {},
        )
        return CacheEntry(key, audio_path, result, meta.get("created_at", ""))

    def put(self, request: SynthesisRequest, result: SynthesisResult) -> CacheEntry:
        """Store audio and alignment together, replacing any existing entry."""
        key = cache_key(request)
        entry_dir = self._entry_dir(key)
        entry_dir.parent.mkdir(parents=True, exist_ok=True)
        audio_file = f"audio.{audio_extension(request.output_format)}"
        created_at = datetime.now(UTC).isoformat(timespec="seconds")
        meta: dict[str, Any] = {
            "cache_schema_version": CACHE_SCHEMA_VERSION,
            "key": key,
            "created_at": created_at,
            "request": request.cache_payload(),
            "audio_file": audio_file,
            "audio_sha256": hashlib.sha256(result.audio).hexdigest(),
            "alignment": result.alignment.to_dict(),
            "normalized_alignment": (
                result.normalized_alignment.to_dict() if result.normalized_alignment else None
            ),
            "usage": result.usage,
        }
        # Build the entry in a temporary sibling directory, then rename it into
        # place so readers never see a half-written entry.
        staging = Path(tempfile.mkdtemp(prefix=f".{key[:8]}-", dir=entry_dir.parent))
        try:
            (staging / audio_file).write_bytes(result.audio)
            (staging / "entry.json").write_text(
                json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            if entry_dir.exists():
                shutil.rmtree(entry_dir)
            os.replace(staging, entry_dir)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return CacheEntry(key, entry_dir / audio_file, result, created_at)
