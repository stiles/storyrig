from __future__ import annotations

import base64
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from storyrig.providers.base import CharacterAlignment, SynthesisRequest, SynthesisResult

MANIFEST = """
schema_version: 1
id: demo
narration:
  voice: test
scenes:
  - id: hook
    narration: Hello there.
    pause_after_s: 0.3
  - id: gap
    duration_s: 0.5
  - id: outro
    narration: Goodbye.
"""


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path, monkeypatch):
    """Keep tests away from the real user config, cache and credentials."""
    config_dir = tmp_path / "user-config"
    config_dir.mkdir()
    (config_dir / "config.yaml").write_text(
        "voices:\n  test:\n    voice_id: voice-123\n    output_format: pcm_16000\n"
    )
    monkeypatch.setenv("STORYRIG_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("STORYRIG_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    return config_dir


@pytest.fixture
def write_manifest(tmp_path):
    def _write(text: str = MANIFEST, name: str = "production.yaml") -> Path:
        project = tmp_path / "project"
        project.mkdir(exist_ok=True)
        path = project / name
        path.write_text(textwrap.dedent(text))
        return path

    return _write


def make_alignment(text: str, per_char_s: float = 0.05) -> CharacterAlignment:
    starts = tuple(round(i * per_char_s, 3) for i in range(len(text)))
    ends = tuple(round((i + 1) * per_char_s, 3) for i in range(len(text)))
    return CharacterAlignment(tuple(text), starts, ends)


def pcm_audio(seconds: float, sample_rate: int = 16000) -> bytes:
    return b"\x00\x00" * round(seconds * sample_rate)


class FakeProvider:
    """Stands in for a paid provider and counts requests."""

    name = "elevenlabs"

    def __init__(self, error: Exception | None = None, fail_on: str | None = None):
        self.requests: list[SynthesisRequest] = []
        self.error = error
        self.fail_on = fail_on

    def synthesize(self, request: SynthesisRequest) -> SynthesisResult:
        self.requests.append(request)
        if self.error and (self.fail_on is None or self.fail_on in request.text):
            raise self.error
        alignment = make_alignment(request.text)
        return SynthesisResult(
            audio=pcm_audio(len(request.text) * 0.05),
            alignment=alignment,
            normalized_alignment=alignment,
            usage={"request_id": f"req-{len(self.requests)}"},
        )


@pytest.fixture
def fake_provider():
    return FakeProvider()


def sdk_response(text: str = "Hi", *, audio: bytes = b"\x00\x00" * 1600, **overrides):
    """A response shaped like the ElevenLabs SDK's raw timestamp response."""
    alignment = SimpleNamespace(
        characters=list(text),
        character_start_times_seconds=[i * 0.1 for i in range(len(text))],
        character_end_times_seconds=[(i + 1) * 0.1 for i in range(len(text))],
    )
    data = {
        "audio_base_64": base64.b64encode(audio).decode(),
        "alignment": alignment,
        "normalized_alignment": alignment,
    }
    data.update(overrides)
    return SimpleNamespace(
        data=SimpleNamespace(**data), headers={"request-id": "abc", "character-cost": "2"}
    )


class FakeSDKClient:
    """Mimics `ElevenLabs().text_to_speech.with_raw_response`."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls: list[dict] = []
        raw = SimpleNamespace(convert_with_timestamps=self._convert)
        self.text_to_speech = SimpleNamespace(with_raw_response=raw)

    def _convert(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
