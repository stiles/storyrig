import json
import shutil
import wave

import pytest
from conftest import MANIFEST
from test_captions import FIXTURE

from storyrig import audio
from storyrig.narration import narrate
from storyrig.timeline import ms_to_frame, write_timeline


def load(path, name="timeline.json"):
    return json.loads((path.parent / "output" / name).read_text())


def test_frames_round_half_up_from_absolute_positions():
    assert [ms_to_frame(ms, 30) for ms in (0, 16, 17, 33, 50, 1000, 41231)] == [
        0,
        0,
        1,
        1,
        2,
        30,
        1237,
    ]
    assert ms_to_frame(1001, 29.97) == 30
    assert ms_to_frame(1000, 23.976) == 24
    assert ms_to_frame(500, 25) == 13  # 12.5 rounds up


def test_timeline_offsets_account_for_pauses_and_silence(write_manifest, fake_provider):
    path = write_manifest()
    narrate(path, provider=fake_provider)
    result = write_timeline(path)
    timeline = load(path)
    assert result["duration_ms"] == timeline["duration_ms"] == 1800
    assert timeline["duration_frames"] == 54
    assert timeline["video"] == {"width": 1080, "height": 1920, "fps": 30.0}
    assert timeline["audio"]["file"] == "narration.mp3"

    hook, gap, outro = timeline["scenes"]
    assert (hook["start_ms"], hook["audio_end_ms"], hook["end_ms"]) == (0, 600, 900)
    assert (hook["pause_after_ms"], hook["start_frame"], hook["end_frame"]) == (300, 0, 27)
    assert (gap["kind"], gap["start_ms"], gap["end_ms"], gap["words"]) == ("silent", 900, 1400, [])
    assert (outro["start_ms"], outro["end_ms"], outro["end_frame"]) == (1400, 1800, 54)
    assert hook["words"] == [
        {"text": "Hello", "start_ms": 0, "end_ms": 250},
        {"text": "there.", "start_ms": 300, "end_ms": 600},
    ]
    assert outro["words"][0] == {"text": "Goodbye.", "start_ms": 1400, "end_ms": 1800}
    assert (hook["captions"], gap["captions"], outro["captions"]) == ([1], [], [2])
    assert [c["start_frame"] for c in timeline["captions"]] == [0, 42]
    assert load(path, "build-report.json")["stages"]["timeline"]["files"]


def test_scenes_are_contiguous_and_assets_are_referenced(write_manifest, fake_provider):
    path = write_manifest(FIXTURE.replace("  - id: last", "  - id: last\n    visual: a/b.png"))
    narrate(path, provider=fake_provider)
    write_timeline(path)
    timeline = load(path)
    scenes = timeline["scenes"]
    assert scenes[0]["start_ms"] == 0 and scenes[0]["start_frame"] == 0
    for current, following in zip(scenes, scenes[1:], strict=False):
        assert current["end_ms"] == following["start_ms"]
        assert current["end_frame"] == following["start_frame"]
    assert scenes[-1]["end_ms"] == timeline["duration_ms"]
    assert scenes[-1]["end_frame"] == timeline["duration_frames"]
    assert sum(s["duration_frames"] for s in scenes) == timeline["duration_frames"]
    assert scenes[-1]["visual"] == "a/b.png"
    for scene in scenes:
        assert scene["duration_ms"] == scene["end_ms"] - scene["start_ms"]
        for word in scene["words"]:
            assert scene["start_ms"] <= word["start_ms"] <= word["end_ms"] <= scene["audio_end_ms"]


def test_rounding_does_not_accumulate_across_many_scenes(write_manifest, fake_provider):
    # Each scene is 1 character (800 samples) plus a 0.0333 s pause (533 samples at
    # 16 kHz = 33.3125 ms). Summing rounded per-scene values would drift by 300 scenes.
    count = 300
    scenes = "".join(
        f"  - {{id: s{i}, narration: a, pause_after_s: 0.0333}}\n" for i in range(count)
    )
    path = write_manifest(
        f"schema_version: 1\nid: many\nnarration: {{voice: test}}\nscenes:\n{scenes}"
    )
    narrate(path, provider=fake_provider)
    write_timeline(path)
    timeline = load(path)
    samples_per_scene = 800 + 533
    for index in (1, 77, 299):
        exact = index * samples_per_scene * 1000 / 16000
        assert abs(timeline["scenes"][index]["start_ms"] - exact) <= 0.5
    exact_total = count * samples_per_scene * 1000 / 16000
    assert abs(timeline["duration_ms"] - exact_total) <= 0.5
    assert abs(sum(50 + 33 for _ in range(count)) - exact_total) > 50  # naive sum drifts


@pytest.mark.skipif(shutil.which("ffprobe") is None, reason="ffprobe not installed")
def test_assembled_audio_matches_the_timeline(write_manifest, fake_provider):
    path = write_manifest()
    report = narrate(path, provider=fake_provider)
    out = path.parent / "output"
    with wave.open(str(out / "narration.wav")) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16000)
        assert wav.getnframes() == 16000 * 1.8
    assert report["total_duration_ms"] == 1800
    # MP3 adds a little encoder padding; it must stay within a couple of frames.
    assert abs(audio.duration_ms(out / "narration.mp3") - 1800) <= 80
    assert {"narration.wav", "narration.mp3", "narration.json"} <= set(report["files"])


def test_narrate_flags_stale_captions_and_timeline(write_manifest, fake_provider):
    path = write_manifest()
    narrate(path, provider=fake_provider)
    write_timeline(path)
    write_manifest(MANIFEST.replace("Goodbye.", "See you."))
    report = narrate(path, provider=fake_provider)
    assert "timeline output may be out of date; run `storyrig timeline` again" in report["warnings"]
    assert not any("captions output" in w for w in report["warnings"])
