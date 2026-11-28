import json
import shutil
import wave

import pytest
from conftest import MANIFEST, FakeProvider, make_alignment

from storyrig import audio
from storyrig.narration import NarrationError, narrate, plan_narration
from storyrig.providers.base import (
    AmbiguousProviderError,
    ProviderAuthError,
    SynthesisResult,
)


def read(path):
    return json.loads(path.read_text())


def test_plan_reports_misses_and_billable_characters_without_synthesis(write_manifest):
    plan = plan_narration(write_manifest())
    assert [s.scene.id for s in plan.to_synthesize] == ["hook", "outro"]
    assert plan.cache_hits == 0
    assert plan.billable_characters == len("Hello there.") + len("Goodbye.")


def test_narrate_writes_the_output_contract(write_manifest, fake_provider):
    path = write_manifest()
    report = narrate(path, provider=fake_provider)
    out = path.parent / "output"

    assert len(fake_provider.requests) == 2
    assert fake_provider.requests[0].voice_id == "voice-123"
    assert (out / "scenes" / "hook.pcm").read_bytes()
    alignment = read(out / "scenes" / "hook.alignment.json")
    assert alignment["text"] == "Hello there."
    assert "".join(alignment["alignment"]["characters"]) == "Hello there."
    assert alignment["normalized_alignment"] is not None

    narration = read(out / "narration.json")
    hook, gap, outro = narration["scenes"]
    # Durations come from the real audio: 12 chars * 0.05 s, 8 chars * 0.05 s.
    assert (hook["start_ms"], hook["duration_ms"], hook["pause_after_ms"]) == (0, 600, 300)
    assert (gap["kind"], gap["start_ms"], gap["duration_ms"]) == ("silent", 900, 500)
    assert (outro["start_ms"], outro["duration_ms"]) == (1400, 400)
    assert narration["total_duration_ms"] == 1800

    assert read(out / "build-report.json") == report
    assert report["cache"] == {"hits": 0, "misses": 2, "synthesized_characters": 20}
    assert report["narration"]["voice_id"] == "voice-123"
    assert report["manifest"]["schema_version"] == 1
    assert [u["scene"] for u in report["usage"]] == ["hook", "outro"]
    assert report["warnings"] == []


def test_repeating_a_build_makes_no_new_request(write_manifest, fake_provider):
    path = write_manifest()
    narrate(path, provider=fake_provider)
    report = narrate(path, provider=fake_provider)
    assert len(fake_provider.requests) == 2
    assert report["cache"]["hits"] == 2 and report["cache"]["misses"] == 0
    assert set(report["files"].values()) == {"unchanged"}
    assert plan_narration(path).billable_characters == 0


def test_repeat_build_needs_no_credentials_or_provider(write_manifest, fake_provider):
    path = write_manifest()
    narrate(path, provider=fake_provider)
    assert narrate(path, offline=True)["cache"]["hits"] == 2
    assert narrate(path)["cache"]["hits"] == 2  # no API key set, none needed


def test_editing_one_scene_regenerates_only_that_scene(write_manifest, fake_provider):
    path = write_manifest()
    narrate(path, provider=fake_provider)
    write_manifest(MANIFEST.replace("Goodbye.", "See you soon."))
    report = narrate(path, provider=fake_provider)
    assert [r.text for r in fake_provider.requests[2:]] == ["See you soon."]
    assert report["cache"] == {"hits": 1, "misses": 1, "synthesized_characters": 13}
    assert "replaced existing output scenes/outro.pcm" in report["warnings"]


def test_force_and_regenerate_bypass_the_cache(write_manifest, fake_provider):
    path = write_manifest()
    narrate(path, provider=fake_provider)
    narrate(path, provider=fake_provider, regenerate=["outro"])
    assert [r.text for r in fake_provider.requests[2:]] == ["Goodbye."]
    narrate(path, provider=fake_provider, force=True)
    assert len(fake_provider.requests) == 5
    with pytest.raises(NarrationError, match="unknown scene"):
        narrate(path, provider=fake_provider, regenerate=["nope"])


def test_offline_fails_clearly_on_a_cache_miss(write_manifest, fake_provider):
    path = write_manifest()
    with pytest.raises(NarrationError, match=r"Offline mode: 2 scene\(s\).*hook, outro"):
        narrate(path, provider=fake_provider, offline=True)
    assert fake_provider.requests == []
    assert not (path.parent / "output").exists()


def test_missing_credentials_fail_before_any_output(write_manifest):
    path = write_manifest()
    with pytest.raises(NarrationError, match="ELEVENLABS_API_KEY is not set"):
        narrate(path)
    assert not (path.parent / "output").exists()


def test_provider_failure_keeps_finished_scenes_cached(write_manifest):
    path = write_manifest()
    failing = FakeProvider(error=AmbiguousProviderError("interrupted"), fail_on="Goodbye")
    with pytest.raises(NarrationError, match=r"Scene 'outro': interrupted.*cached: hook"):
        narrate(path, provider=failing)
    assert not (path.parent / "output" / "build-report.json").exists()

    working = FakeProvider()
    narrate(path, provider=working)
    assert [r.text for r in working.requests] == ["Goodbye."]  # hook was not billed twice


def test_auth_failure_is_reported_with_the_scene(write_manifest):
    failing = FakeProvider(error=ProviderAuthError("rejected the credentials"))
    with pytest.raises(NarrationError, match="Scene 'hook': rejected the credentials"):
        narrate(write_manifest(), provider=failing)


def test_unknown_voice_and_missing_voice_id_are_actionable(write_manifest, isolated_environment):
    path = write_manifest(MANIFEST.replace("voice: test", "voice: nobody"))
    with pytest.raises(NarrationError, match="Unknown voice 'nobody'.*documentary, test"):
        plan_narration(path)
    (isolated_environment / "config.yaml").write_text("voices:\n  test:\n    model: m\n")
    with pytest.raises(NarrationError, match="No voice ID for voice preset 'test'"):
        plan_narration(write_manifest())


def test_project_config_and_manifest_override_presets(write_manifest, fake_provider):
    path = write_manifest(
        MANIFEST.replace("voice: test", "voice: test\n  settings: {stability: 0.9}")
    )
    (path.parent / "storyrig.yaml").write_text(
        "voices:\n  test:\n    voice_id: project-voice\n"
        "    settings: {stability: 0.1, speed: 1.1}\n"
    )
    narrate(path, provider=fake_provider)
    request = fake_provider.requests[0]
    assert request.voice_id == "project-voice"
    assert request.output_format == "pcm_16000"  # still inherited from user config
    assert request.settings == {"stability": 0.9, "speed": 1.1}


def test_spoken_text_is_what_gets_synthesized(write_manifest, fake_provider):
    path = write_manifest(
        """
        schema_version: 1
        id: demo
        narration: {voice: test}
        scenes:
          - id: outro
            narration: Visit FeelLikeLA.com.
            spoken_text: Visit Feel Like LA dot com.
            display_text: Visit FeelLikeLA.com
        """
    )
    narrate(path, provider=fake_provider)
    assert fake_provider.requests[0].text == "Visit Feel Like LA dot com."
    scene = read(path.parent / "output" / "narration.json")["scenes"][0]
    assert scene["text"] == "Visit FeelLikeLA.com."
    assert scene["spoken_text"] == "Visit Feel Like LA dot com."
    assert scene["display_text"] == "Visit FeelLikeLA.com"


def test_alignment_past_the_end_of_audio_is_a_warning(write_manifest):
    class LongAlignment(FakeProvider):
        def synthesize(self, request):
            return SynthesisResult(
                audio=b"\x00\x00" * 1600,  # 0.1 s
                alignment=make_alignment(request.text, per_char_s=0.5),
            )

    report = narrate(write_manifest(), provider=LongAlignment())
    assert any("after the audio ends" in w for w in report["warnings"])


def test_output_dir_and_stray_file_warning(write_manifest, fake_provider, tmp_path):
    path = write_manifest()
    out = tmp_path / "elsewhere"
    (out / "scenes").mkdir(parents=True)
    (out / "scenes" / "deleted-scene.pcm").write_bytes(b"old")
    report = narrate(path, provider=fake_provider, output_dir=out)
    assert (out / "narration.json").exists()
    assert "output file scenes/deleted-scene.pcm is not part of this manifest" in report["warnings"]
    assert (out / "scenes" / "deleted-scene.pcm").exists()  # never deleted automatically


def test_outputs_and_cache_never_contain_the_api_key(write_manifest, fake_provider, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-super-secret")
    path = write_manifest()
    narrate(path, provider=fake_provider)
    for file in path.parent.parent.rglob("*"):
        if file.is_file():
            assert b"sk-super-secret" not in file.read_bytes(), file


def test_api_key_is_read_from_project_dotenv(write_manifest):
    from storyrig.config import load_config

    path = write_manifest()
    assert load_config(path.parent).api_key("elevenlabs") is None
    (path.parent / ".env").write_text("ELEVENLABS_API_KEY=from-dotenv\n")
    assert load_config(path.parent).api_key("elevenlabs") == "from-dotenv"


@pytest.mark.skipif(shutil.which("ffprobe") is None, reason="ffprobe not installed")
def test_duration_is_measured_from_real_audio_with_ffprobe(tmp_path):
    path = tmp_path / "tone.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(44100)
        wav.writeframes(b"\x00\x00" * 33075)  # 0.75 s
    assert audio.duration_ms(path, "wav_44100") == 750
    assert audio.duration_ms(path) == 750
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"not audio")
    with pytest.raises(audio.AudioToolError):
        audio.duration_ms(bad, "mp3_44100_128")


CONTEXT_MANIFEST = """
schema_version: 1
id: demo
narration:
  voice: test
  context: adjacent
scenes:
  - id: one
    narration: First line.
  - id: gap
    duration_s: 0.5
  - id: two
    narration: Second line, LAX.
    spoken_text: Second line, L-A-X.
  - id: three
    narration: Third line.
"""


def test_context_is_off_by_default(write_manifest, fake_provider):
    report = narrate(write_manifest(), provider=fake_provider)
    assert all(r.previous_text is None and r.next_text is None for r in fake_provider.requests)
    assert report["narration"]["context"] == "none"


def test_adjacent_context_uses_neighbouring_spoken_text(write_manifest, fake_provider):
    path = write_manifest(CONTEXT_MANIFEST)
    report = narrate(path, provider=fake_provider)
    one, two, three = fake_provider.requests
    # Silent scenes are skipped and spoken_text is what the neighbours see.
    assert (one.previous_text, one.next_text) == (None, "Second line, L-A-X.")
    assert (two.previous_text, two.next_text) == ("First line.", "Third line.")
    assert (three.previous_text, three.next_text) == ("Second line, L-A-X.", None)
    assert report["narration"]["context"] == "adjacent"
    # Context is not spoken: only the scene's own text is aligned and counted.
    assert report["cache"]["synthesized_characters"] == sum(
        len(r.text) for r in fake_provider.requests
    )
    assert plan_narration(path).billable_characters == 0


def test_turning_context_on_resynthesizes_and_off_reuses_the_old_takes(
    write_manifest, fake_provider
):
    plain = CONTEXT_MANIFEST.replace("  context: adjacent\n", "")
    narrate(write_manifest(plain), provider=fake_provider)
    assert len(fake_provider.requests) == 3
    path = write_manifest(CONTEXT_MANIFEST)
    assert len(plan_narration(path).to_synthesize) == 3
    narrate(path, provider=fake_provider)
    assert len(fake_provider.requests) == 6
    assert plan_narration(write_manifest(plain)).to_synthesize == []


def test_editing_a_scene_with_context_resynthesizes_its_neighbours(write_manifest, fake_provider):
    path = write_manifest(CONTEXT_MANIFEST)
    narrate(path, provider=fake_provider)
    plan = plan_narration(write_manifest(CONTEXT_MANIFEST.replace("Third line.", "Last line.")))
    assert [s.scene.id for s in plan.to_synthesize] == ["two", "three"]
    assert [s.scene.id for s in plan.scenes if s.cached] == ["one"]


REMOVED_OUTRO = MANIFEST.replace("  - id: outro\n    narration: Goodbye.\n", "")


def test_prune_deletes_files_of_removed_scenes_only_when_asked(write_manifest, fake_provider):
    path = write_manifest()
    narrate(path, provider=fake_provider)
    scenes = path.parent / "output" / "scenes"
    write_manifest(REMOVED_OUTRO)

    report = narrate(path, offline=True)
    assert report["pruned"] == []
    assert (scenes / "outro.pcm").exists()

    report = narrate(path, offline=True, prune=True)
    assert report["pruned"] == ["scenes/outro.alignment.json", "scenes/outro.pcm"]
    assert sorted(p.name for p in scenes.iterdir()) == ["hook.alignment.json", "hook.pcm"]
    assert not any("not part of this manifest" in w for w in report["warnings"])
    # The cache is untouched, so restoring the scene costs nothing.
    assert plan_narration(write_manifest()).billable_characters == 0


def test_prune_keeps_approved_takes(write_manifest, fake_provider):
    from storyrig.approval import approve

    path = write_manifest()
    narrate(path, provider=fake_provider)
    approve(path, scenes=["outro"])
    write_manifest(REMOVED_OUTRO)
    report = narrate(path, offline=True, prune=True)
    assert report["pruned"] == []
    assert "kept scenes/outro.pcm: it belongs to an approved take" in report["warnings"]
    assert (path.parent / "output" / "scenes" / "outro.pcm").exists()
