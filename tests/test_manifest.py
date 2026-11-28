import pytest

from storyrig.manifest import ManifestError, load_manifest, manifest_warnings, parse_manifest


def base(**overrides):
    data = {"schema_version": 1, "id": "demo", "scenes": [{"id": "a", "narration": "Hello."}]}
    data.update(overrides)
    return data


def test_valid_manifest_gets_vertical_defaults():
    manifest = parse_manifest(base())
    assert (manifest.video.width, manifest.video.height, manifest.video.fps) == (1080, 1920, 30)
    assert manifest.scenes[0].pause_after_s == 0


def test_planning_doc_example_validates(write_manifest):
    path = write_manifest(
        """
        schema_version: 1
        id: coastal-weather
        project: feellike-la
        video: {width: 1080, height: 1920, fps: 30}
        narration: {provider: elevenlabs, voice: documentary, model: eleven_multilingual_v2}
        captions: {enabled: true, preset: editorial}
        scenes:
          - id: hook
            narration: Los Angeles can feel like two different cities on the same afternoon.
            visual: assets/la-map.png
            pause_after_s: 0.3
          - id: outro
            narration: Explore the weather at Feel Like LA dot com.
        """
    )
    manifest, resolved = load_manifest(path)
    assert manifest.id == "coastal-weather"
    assert manifest_warnings(manifest, resolved) == [
        "scene 'hook': visual not found: assets/la-map.png"
    ]


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"schema_version": 2}, "unknown schema_version 2"),
        ({"video": {"width": 0}}, "video.width"),
        ({"video": {"height": -1920}}, "video.height"),
        ({"video": {"fps": 0}}, "video.fps"),
        ({"scenes": []}, "scenes"),
        ({"scenes": [{"id": "a", "narration": "x", "pause_after_s": -1}]}, "pause_after_s"),
        (
            {"scenes": [{"id": "a", "narration": "x"}, {"id": "a", "narration": "y"}]},
            "duplicate scene id(s): a",
        ),
        ({"scenes": [{"id": "a"}]}, "needs duration_s"),
        ({"scenes": [{"id": "a", "narration": "   "}]}, "must not be blank"),
        ({"scenes": [{"id": "a", "narration": "x", "duration_s": 2}]}, "silent scenes"),
        ({"scenes": [{"id": "../a", "narration": "x"}]}, "scenes.0.id"),
        ({"scenes": [{"id": "a", "narration": "x", "narraton": "typo"}]}, "narraton"),
        ({"api_key": "secret"}, "api_key"),
    ],
)
def test_invalid_manifests_are_rejected(overrides, expected):
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(base(**overrides))
    assert expected in str(excinfo.value)


def test_spoken_text_overrides_narration_for_synthesis():
    manifest = parse_manifest(
        base(scenes=[{"id": "a", "narration": "FeelLikeLA.com", "spoken_text": "Feel Like LA"}])
    )
    assert manifest.scenes[0].text_to_speak == "Feel Like LA"


def test_missing_file_and_bad_yaml(tmp_path):
    with pytest.raises(ManifestError, match="Cannot read manifest"):
        load_manifest(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("scenes: [unclosed")
    with pytest.raises(ManifestError, match="not valid YAML"):
        load_manifest(bad)
    bad.write_text("- just a list")
    with pytest.raises(ManifestError, match="mapping"):
        load_manifest(bad)


def test_context_must_be_a_known_mode():
    data = {"schema_version": 1, "id": "demo", "scenes": [{"id": "a", "narration": "Hello."}]}
    assert parse_manifest(data).narration.context == "none"
    data["narration"] = {"context": "adjacent"}
    assert parse_manifest(data).narration.context == "adjacent"
    data["narration"] = {"context": "everything"}
    with pytest.raises(ManifestError, match="narration.context"):
        parse_manifest(data)
