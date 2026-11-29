import subprocess

import pytest
from conftest import MANIFEST
from typer.testing import CliRunner

from storyrig.build import build, new_production, templates
from storyrig.cli import app
from storyrig.manifest import ManifestError, load_manifest
from storyrig.narration import NarrationError

runner = CliRunner()

WITH_VISUALS = """
schema_version: 1
id: demo
video: {width: 180, height: 320, fps: 30}
narration:
  voice: test
scenes:
  - id: hook
    narration: Hello there.
    visual: a.png
  - id: outro
    narration: Goodbye.
    visual: a.png
"""


def still(path):
    source = "color=c=red:s=180x320"
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, "-frames:v", "1"]
    subprocess.run([*command, str(path)], check=True)


def test_build_without_visuals_stops_before_render(write_manifest, fake_provider):
    path = write_manifest()
    result = build(path, provider=fake_provider)
    out = path.parent / "output"
    assert result["rendered"] is False and "render" not in result["stages"]
    assert result["synthesized_characters"] == 20
    for name in ("narration.wav", "captions.srt", "timeline.json"):
        assert (out / name).is_file()
    assert not (out / "video.mp4").exists()


def test_build_with_visuals_renders_and_repeats_for_free(write_manifest, fake_provider):
    path = write_manifest(WITH_VISUALS)
    still(path.parent / "a.png")
    result = build(path, provider=fake_provider, burn_captions=True)
    assert result["rendered"] and result["stages"]["render"]["captions_burned_in"] == 2
    assert (path.parent / "output" / "video.mp4").is_file()
    again = build(path, offline=True)
    assert again["synthesized_characters"] == 0
    assert len(fake_provider.requests) == 2


def test_build_offline_refuses_new_text_and_writes_nothing_downstream(write_manifest):
    path = write_manifest()
    with pytest.raises(NarrationError, match="Offline mode"):
        build(path, offline=True)
    assert not (path.parent / "output" / "timeline.json").exists()


def test_build_reports_warnings_with_their_stage(write_manifest, fake_provider):
    path = write_manifest(WITH_VISUALS)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=320x180"]
        + ["-frames:v", "1", str(path.parent / "a.png")],
        check=True,
    )
    result = build(path, provider=fake_provider)
    assert any(w.startswith("render: scene 'hook'") for w in result["warnings"])


def test_new_writes_a_valid_manifest_and_never_overwrites(tmp_path):
    assert "data-story" in templates()
    path = new_production("la-heat", directory=tmp_path / "story")
    manifest, _ = load_manifest(path)
    assert manifest.id == "la-heat" and len(manifest.scenes) == 4
    assert all(scene.visual is None for scene in manifest.scenes)
    path.write_text(path.read_text() + "# edited\n")
    with pytest.raises(ManifestError, match="already exists"):
        new_production("la-heat", directory=tmp_path / "story")
    assert path.read_text().endswith("# edited\n")


def test_new_rejects_bad_ids_and_unknown_templates(tmp_path):
    with pytest.raises(ManifestError, match="not a valid ID"):
        new_production("la heat", directory=tmp_path / "story")
    with pytest.raises(ManifestError, match="Unknown template 'quiz'. Available: data-story"):
        new_production("la-heat", directory=tmp_path / "story", template="quiz")
    assert not (tmp_path / "story").exists()


def test_cli_new_then_offline_build_explains_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["new", "la-heat"])
    assert result.exit_code == 0, result.output
    manifest = tmp_path / "la-heat" / "production.yaml"
    assert manifest.is_file()
    assert runner.invoke(app, ["validate", str(manifest)]).exit_code == 0
    result = runner.invoke(app, ["build", str(manifest), "--offline"])
    assert result.exit_code == 1
    assert "4 scene(s) to synthesize" in result.output and "Offline mode" in result.output


def test_cli_build_summarizes_each_stage(write_manifest, monkeypatch, fake_provider):
    path = write_manifest(MANIFEST)
    monkeypatch.setattr("storyrig.narration.default_provider", lambda *a, **k: fake_provider)
    result = runner.invoke(app, ["build", str(path)])
    assert result.exit_code == 0, result.output
    assert "20 character(s) synthesized" in result.output
    assert "Captions: 2 cue(s)" in result.output
    assert "Video: skipped, because no scene has a visual." in result.output
