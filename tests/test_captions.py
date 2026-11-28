import json

import pytest
from conftest import MANIFEST, make_alignment

from storyrig.alignment import words_from_alignment
from storyrig.captions import (
    CaptionStyle,
    map_display_text,
    segment,
    to_srt,
    to_vtt,
    wrap,
    write_captions,
)
from storyrig.narration import NarrationError, narrate
from storyrig.providers.base import SynthesisResult

STYLE = CaptionStyle(max_line_chars=32, max_lines=2)
LONG = (
    "Near the beach, the Pacific acts like a giant air conditioner. Cool, damp air drifts in "
    "overnight, and by morning a low gray blanket of cloud is sitting over the coast. Locals "
    "call it June Gloom, though it rarely checks the calendar."
)


def cue_texts(text, style=STYLE):
    groups = segment(words_from_alignment(make_alignment(text)), style)
    return [" ".join(w.text for w in group) for group in groups]


def test_cues_break_at_sentences_and_fit_the_line_limits():
    cues = cue_texts(LONG)
    assert cues[0] == "Near the beach, the Pacific acts like a giant air conditioner."
    assert " ".join(cues) == LONG  # nothing lost or reordered
    for cue in cues:
        lines = wrap(cue, STYLE)
        assert len(lines) <= 2 and all(len(line) <= 32 for line in lines), lines


def test_long_sentences_split_evenly_without_orphans():
    cues = cue_texts(LONG)
    assert "Cool, damp air drifts in overnight," in cues
    assert all(len(cue.split()) >= 3 for cue in cues), cues


def test_abbreviations_and_initials_do_not_end_a_cue():
    assert cue_texts("Dr. Smith flew to L.A. today. Then she left.") == [
        "Dr. Smith flew to L.A. today.",
        "Then she left.",
    ]
    assert cue_texts("It grew 3.5 percent. Really?") == ["It grew 3.5 percent.", "Really?"]
    assert cue_texts('She said "stop." He did.') == ['She said "stop."', "He did."]


def test_single_line_preset_and_overlong_word():
    compact = CaptionStyle(max_line_chars=18, max_lines=1)
    cues = cue_texts("The other half depends on where you're standing.", compact)
    assert all(len(cue) <= 18 for cue in cues), cues
    assert cue_texts("Supercalifragilisticexpialidocious!", compact) == [
        "Supercalifragilisticexpialidocious!"
    ]


def test_two_line_cues_are_balanced():
    assert wrap("If you've spent a summer in Los Angeles,", STYLE) == [
        "If you've spent a",
        "summer in Los Angeles,",
    ]
    assert wrap("Which part?", STYLE) == ["Which part?"]


def test_display_text_identical_words_map_one_to_one():
    words = words_from_alignment(make_alignment("it rose five percent."))
    units, exact = map_display_text(words, "It rose FIVE percent!")
    assert exact
    assert [(u.text, u.start_ms, u.end_ms) for u in units] == [
        ("It", words[0].start_ms, words[0].end_ms),
        ("rose", words[1].start_ms, words[1].end_ms),
        ("FIVE", words[2].start_ms, words[2].end_ms),
        ("percent!", words[3].start_ms, words[3].end_ms),
    ]


def test_display_text_replacement_spans_the_spoken_words_it_stands_for():
    words = words_from_alignment(make_alignment("Visit Feel Like LA dot com today."))
    units, exact = map_display_text(words, "Visit FeelLikeLA.com today.")
    assert not exact
    assert [u.text for u in units] == ["Visit", "FeelLikeLA.com", "today."]
    assert (units[1].start_ms, units[1].end_ms) == (words[1].start_ms, words[5].end_ms)
    assert units[2] == words[6]


def test_display_text_numbers_and_extra_tokens():
    words = words_from_alignment(make_alignment("It rose twenty five percent in May."))
    units, exact = map_display_text(words, "It rose 25% in May. (Source: NWS)")
    assert not exact
    assert [u.text for u in units] == ["It", "rose", "25%", "in", "May. (Source: NWS)"]
    assert (units[2].start_ms, units[2].end_ms) == (words[2].start_ms, words[4].end_ms)
    assert all(a.end_ms <= b.start_ms for a, b in zip(units, units[1:], strict=False))


def read(path, name):
    return (path.parent / "output" / name).read_text()


def test_caption_files_are_written_in_all_three_formats(write_manifest, fake_provider):
    path = write_manifest()
    narrate(path, provider=fake_provider)
    result = write_captions(path)
    assert result["cues"] == 2 and result["warnings"] == []
    # hook: 12 chars * 50 ms; 300 ms pause; 500 ms silent scene; outro starts at 1400 ms.
    assert read(path, "captions.srt") == (
        "1\n00:00:00,000 --> 00:00:00,600\nHello there.\n\n"
        "2\n00:00:01,400 --> 00:00:01,800\nGoodbye.\n"
    )
    assert read(path, "captions.vtt") == (
        "WEBVTT\n\n"
        "1\n00:00:00.000 --> 00:00:00.600\nHello there.\n\n"
        "2\n00:00:01.400 --> 00:00:01.800\nGoodbye.\n"
    )
    document = json.loads(read(path, "captions.json"))
    assert document["style"] == {"max_line_chars": 32, "max_lines": 2}
    assert document["duration_ms"] == 1800
    assert document["cues"][0]["words"] == [
        {"text": "Hello", "start_ms": 0, "end_ms": 250},
        {"text": "there.", "start_ms": 300, "end_ms": 600},
    ]
    assert document["cues"][1]["scene"] == "outro"
    report = json.loads(read(path, "build-report.json"))
    assert set(report["stages"]["captions"]["files"]) == {
        "captions.srt",
        "captions.vtt",
        "captions.json",
    }


FIXTURE = """
schema_version: 1
id: fixture
narration: {voice: test}
scenes:
  - id: numbers
    narration: In 2024, 3.5 million people visited — up 12% from $1,200 a.m. totals! Why?
    pause_after_s: 0.333
  - id: silence
    duration_s: 1.25
    pause_after_s: 0.1
  - id: unicode
    narration: Café déjà vu, señor. 東京 is “naïve”… 🎉 Fin.
    pause_after_s: 0.2
  - id: long
    narration: >-
      Drive inland, and things change fast. The hills block that ocean air, the clouds burn
      away, and the valleys heat up under a clear sky.
  - id: last
    narration: Done.
"""


def test_captions_are_monotonic_nonoverlapping_and_bounded(write_manifest, fake_provider):
    path = write_manifest(FIXTURE)
    narrate(path, provider=fake_provider)
    assert write_captions(path)["warnings"] == []
    narration = json.loads(read(path, "narration.json"))
    scenes = {s["id"]: s for s in narration["scenes"]}
    cues = json.loads(read(path, "captions.json"))["cues"]

    assert [c["index"] for c in cues] == list(range(1, len(cues) + 1))
    previous_end = 0
    for cue in cues:
        scene = scenes[cue["scene"]]
        assert previous_end <= cue["start_ms"] < cue["end_ms"], cue
        # A cue stays inside its own scene's audio: never in a pause or silent scene.
        assert scene["start_ms"] <= cue["start_ms"] and cue["end_ms"] <= scene["end_ms"], cue
        assert all(len(line) <= 32 for line in cue["lines"]) and len(cue["lines"]) <= 2
        word_times = [(w["start_ms"], w["end_ms"]) for w in cue["words"]]
        assert word_times == sorted(word_times)
        assert cue["start_ms"] <= word_times[0][0] and word_times[-1][1] <= cue["end_ms"]
        previous_end = cue["end_ms"]
    assert previous_end <= narration["audio"]["duration_ms"]
    assert "silence" not in {c["scene"] for c in cues}
    # Every spoken word appears exactly once, in order.
    spoken = " ".join(s["spoken_text"] for s in narration["scenes"] if s["kind"] == "narrated")
    assert " ".join(w["text"] for c in cues for w in c["words"]) == spoken


def test_alignment_running_past_the_audio_is_clamped(write_manifest):
    from conftest import FakeProvider

    class LongAlignment(FakeProvider):
        def synthesize(self, request):
            return SynthesisResult(
                audio=b"\x00\x00" * 8000,  # 0.5 s
                alignment=make_alignment(request.text, per_char_s=0.1),
            )

    path = write_manifest(MANIFEST)
    narrate(path, provider=LongAlignment())
    result = write_captions(path)
    cues = json.loads(read(path, "captions.json"))["cues"]
    assert cues[0]["end_ms"] == 500  # "Hello there." alignment claims 1200 ms
    assert all(c["end_ms"] <= 1800 for c in cues)
    assert result["warnings"] == []


def test_display_text_is_used_and_flagged_for_review(write_manifest, fake_provider):
    path = write_manifest(
        """
        schema_version: 1
        id: demo
        narration: {voice: test}
        scenes:
          - id: outro
            narration: Visit FeelLikeLA.com today.
            spoken_text: Visit Feel Like LA dot com today.
            display_text: Visit FeelLikeLA.com today.
        """
    )
    narrate(path, provider=fake_provider)
    result = write_captions(path)
    assert "FeelLikeLA.com" in read(path, "captions.srt")
    assert "dot com" not in read(path, "captions.srt")
    assert len(result["warnings"]) == 1 and "Review these captions" in result["warnings"][0]


def test_presets_overrides_and_disabled(write_manifest, fake_provider):
    text = "The other half depends on where you're standing."
    base = "schema_version: 1\nid: demo\nnarration: {{voice: test}}\ncaptions: {}\nscenes:\n"
    base += f"  - id: a\n    narration: {text}\n"

    path = write_manifest(base.format("{preset: compact}"))
    narrate(path, provider=fake_provider)
    write_captions(path)
    cues = json.loads(read(path, "captions.json"))["cues"]
    assert len(cues) > 1 and all(len(c["lines"]) == 1 and len(c["text"]) <= 18 for c in cues)

    path = write_manifest(base.format("{max_line_chars: 24, max_lines: 3}"))
    narrate(path, provider=fake_provider)
    write_captions(path)
    assert json.loads(read(path, "captions.json"))["style"] == {
        "max_line_chars": 24,
        "max_lines": 3,
    }

    path = write_manifest(base.format("{preset: nope}"))
    narrate(path, provider=fake_provider)
    with pytest.raises(NarrationError, match="Unknown caption preset 'nope'.*compact, editorial"):
        write_captions(path)

    path = write_manifest(base.format("{enabled: false}"))
    narrate(path, provider=fake_provider)
    assert write_captions(path)["enabled"] is False


def test_captions_need_current_narration(write_manifest, fake_provider):
    path = write_manifest()
    with pytest.raises(NarrationError, match="No narration found.*storyrig narrate"):
        write_captions(path)
    narrate(path, provider=fake_provider)
    write_manifest(MANIFEST.replace("Goodbye.", "See you."))
    with pytest.raises(NarrationError, match="manifest has changed since narration was built"):
        write_captions(path)
    assert len(fake_provider.requests) == 2  # captions never call the provider

    write_manifest()
    (path.parent / "output" / "scenes" / "hook.alignment.json").write_text("{}")
    with pytest.raises(NarrationError, match="Alignment for scene 'hook' is missing or damaged"):
        write_captions(path)


def test_srt_and_vtt_formatting_details():
    from storyrig.alignment import Word
    from storyrig.captions import Cue

    cue = Cue(1, "a", 3_723_004, 3_725_050, ("Q&A <live>", "second line"), (Word("x", 0, 1),))
    assert to_srt([cue]) == "1\n01:02:03,004 --> 01:02:05,050\nQ&A <live>\nsecond line\n"
    assert to_vtt([cue]) == (
        "WEBVTT\n\n1\n01:02:03.004 --> 01:02:05.050\nQ&amp;A &lt;live&gt;\nsecond line\n"
    )
    assert to_srt([]) == "" and to_vtt([]) == "WEBVTT\n"


def test_captions_show_the_narration_when_spoken_text_respells_it(write_manifest, fake_provider):
    path = write_manifest(
        """
        schema_version: 1
        id: demo
        narration: {voice: test}
        scenes:
          - id: a
            narration: On Sept. 9, it hit 99 at LAX.
            spoken_text: On September 9, it hit 99 at L-A-X.
        """
    )
    narrate(path, provider=fake_provider)
    result = write_captions(path)
    assert fake_provider.requests[0].text == "On September 9, it hit 99 at L-A-X."
    assert "On Sept. 9, it hit 99 at LAX." in read(path, "captions.srt")
    assert result["warnings"] == []  # same word count, so timing maps one to one
