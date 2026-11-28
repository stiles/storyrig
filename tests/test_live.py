"""Opt-in live smoke test. Makes one small PAID ElevenLabs request.

Run with:
    STORYRIG_LIVE_TEST=1 ELEVENLABS_API_KEY=... uv run pytest tests/test_live.py -s

Optionally set STORYRIG_LIVE_VOICE_ID; otherwise the built-in `documentary`
preset is used.
"""

import os
import textwrap

import pytest

LIVE = os.environ.get("STORYRIG_LIVE_TEST") == "1"
LIVE_KEY = os.environ.get("ELEVENLABS_API_KEY")

pytestmark = pytest.mark.skipif(
    not (LIVE and LIVE_KEY),
    reason="live test is opt-in: set STORYRIG_LIVE_TEST=1 and ELEVENLABS_API_KEY",
)


def test_live_synthesis_returns_audio_and_alignment(tmp_path, monkeypatch):
    from storyrig.narration import narrate

    monkeypatch.setenv("ELEVENLABS_API_KEY", LIVE_KEY)  # the autouse fixture removed it
    voice = os.environ.get("STORYRIG_LIVE_VOICE_ID")
    voice_line = f"voice_id: {voice}" if voice else "voice: documentary"
    manifest = tmp_path / "production.yaml"
    manifest.write_text(
        textwrap.dedent(
            f"""
            schema_version: 1
            id: live-smoke
            narration:
              {voice_line}
            scenes:
              - id: hello
                narration: Testing, one two.
            """
        )
    )
    report = narrate(manifest)
    assert report["cache"]["misses"] == 1
    assert report["scenes"][0]["duration_ms"] > 300
    assert report["warnings"] == []
    assert (tmp_path / "output" / "scenes" / "hello.mp3").stat().st_size > 1000

    again = narrate(manifest)
    assert again["cache"] == {"hits": 1, "misses": 0, "synthesized_characters": 0}
