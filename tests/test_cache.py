import dataclasses
import json

from conftest import make_alignment, pcm_audio

from storyrig.cache import Cache, cache_key
from storyrig.providers.base import SynthesisRequest, SynthesisResult

REQUEST = SynthesisRequest(
    provider="elevenlabs",
    model="model-a",
    voice_id="voice-1",
    text="Hello.",
    output_format="pcm_16000",
    settings={"stability": 0.5, "speed": 1.0},
)


def result(text="Hello."):
    return SynthesisResult(pcm_audio(0.3), make_alignment(text), None, {"request_id": "r1"})


def test_key_is_stable_and_ignores_setting_order():
    reordered = dataclasses.replace(REQUEST, settings={"speed": 1.0, "stability": 0.5})
    assert cache_key(REQUEST) == cache_key(reordered)
    assert len(cache_key(REQUEST)) == 64


def test_every_synthesis_input_changes_the_key():
    variants = [
        {"model": "model-b"},
        {"voice_id": "voice-2"},
        {"text": "Hello!"},
        {"text": "hello."},
        {"output_format": "mp3_44100_128"},
        {"settings": {"stability": 0.6, "speed": 1.0}},
        {"language_code": "en"},
        {"seed": 7},
        {"pronunciation_dictionaries": ({"id": "d1", "version_id": "v1"},)},
        {"pronunciation_dictionaries": ({"id": "d1", "version_id": "v2"},)},
        {"previous_text": "Before."},
        {"previous_text": "Before!"},
        {"next_text": "Before."},
        {"previous_text": "Before.", "next_text": "After."},
    ]
    keys = {cache_key(dataclasses.replace(REQUEST, **v)) for v in variants}
    assert len(keys) == len(variants)
    assert cache_key(REQUEST) not in keys


def test_key_without_context_matches_entries_written_before_context_existed():
    # Pinned: changing this key orphans every take already paid for.
    assert cache_key(REQUEST) == "7536451cac4badcaf7e95401dff58eb470804bfeef5f9e794d9f600c942a3bb1"
    assert "previous_text" not in REQUEST.cache_payload()
    assert "next_text" not in REQUEST.cache_payload()


def test_round_trip(tmp_path):
    cache = Cache(tmp_path)
    assert cache.get(REQUEST) is None
    stored = cache.put(REQUEST, result())
    hit = cache.get(REQUEST)
    assert hit is not None
    assert hit.key == stored.key == cache_key(REQUEST)
    assert hit.result.audio == result().audio
    assert hit.result.alignment == make_alignment("Hello.")
    assert hit.result.usage == {"request_id": "r1"}
    assert hit.audio_path.name == "audio.pcm"
    assert not [p for p in tmp_path.rglob("*") if p.name.startswith(".")]  # no staging left


def test_corrupt_audio_is_a_miss(tmp_path):
    cache = Cache(tmp_path)
    entry = cache.put(REQUEST, result())
    entry.audio_path.write_bytes(b"tampered")
    assert cache.get(REQUEST) is None


def test_corrupt_metadata_is_a_miss(tmp_path):
    cache = Cache(tmp_path)
    entry = cache.put(REQUEST, result())
    meta_path = entry.audio_path.parent / "entry.json"
    meta = json.loads(meta_path.read_text())
    meta["alignment"]["end_s"] = meta["alignment"]["end_s"][:-1]
    meta_path.write_text(json.dumps(meta))
    assert cache.get(REQUEST) is None
    meta_path.write_text("{not json")
    assert cache.get(REQUEST) is None


def test_put_replaces_a_damaged_entry(tmp_path):
    cache = Cache(tmp_path)
    entry = cache.put(REQUEST, result())
    entry.audio_path.write_bytes(b"tampered")
    cache.put(REQUEST, result())
    assert cache.get(REQUEST) is not None


def test_entry_metadata_contains_no_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-super-secret")
    entry = Cache(tmp_path).put(REQUEST, result())
    assert "sk-super-secret" not in (entry.audio_path.parent / "entry.json").read_text()
