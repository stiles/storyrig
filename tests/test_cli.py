from typer.testing import CliRunner

import storyrig.narration
from storyrig.cli import app

runner = CliRunner()


def test_version_and_help():
    assert runner.invoke(app, ["--version"]).output.startswith("storyrig ")
    result = runner.invoke(app, ["--help"])
    for command in ("doctor", "validate", "narrate"):
        assert command in result.output


def test_doctor_reports_setup_without_printing_the_key(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-super-secret")
    result = runner.invoke(app, ["doctor"])
    assert "ELEVENLABS_API_KEY: found" in result.output
    assert "voice 'test': elevenlabs voice-123" in result.output
    assert "sk-super-secret" not in result.output


def test_doctor_fails_when_ffprobe_is_missing(monkeypatch):
    monkeypatch.setattr("storyrig.audio.tool_version", lambda name: None)
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert "ffprobe: not found" in result.output


def test_validate_ok_and_invalid(write_manifest):
    result = runner.invoke(app, ["validate", str(write_manifest())])
    assert result.exit_code == 0
    assert "OK: demo (schema 1), 3 scene(s), 2 narrated, 20 spoken characters" in result.output

    bad = write_manifest("schema_version: 9\nid: x\nscenes: [{id: a, narration: hi}]\n", "bad.yaml")
    result = runner.invoke(app, ["validate", str(bad)])
    assert result.exit_code == 1
    assert "unknown schema_version 9" in result.output


def test_dry_run_previews_cost_and_makes_no_request(write_manifest, monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("dry run must not build a provider")

    monkeypatch.setattr(storyrig.narration, "default_provider", explode)
    path = write_manifest()
    result = runner.invoke(app, ["narrate", str(path), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "2 scene(s) to synthesize, 0 cached, 20 billable input characters" in result.output
    assert "no synthesis request was made" in result.output
    assert not (path.parent / "output").exists()


def test_narrate_end_to_end_then_offline(write_manifest, fake_provider, monkeypatch):
    monkeypatch.setattr(storyrig.narration, "default_provider", lambda name, config: fake_provider)
    path = write_manifest()
    result = runner.invoke(app, ["narrate", str(path)])
    assert result.exit_code == 0, result.output
    assert "Wrote 8 file(s)" in result.output
    assert "1.80 s" in result.output

    result = runner.invoke(app, ["narrate", str(path), "--offline"])
    assert result.exit_code == 0
    assert "0 scene(s) to synthesize, 2 cached, 0 billable input characters" in result.output
    assert len(fake_provider.requests) == 2


def test_narrate_failures_exit_nonzero(write_manifest):
    path = write_manifest()
    result = runner.invoke(app, ["narrate", str(path)])
    assert result.exit_code == 1
    assert "ELEVENLABS_API_KEY is not set" in result.output

    result = runner.invoke(app, ["narrate", str(path), "--offline"])
    assert result.exit_code == 1
    assert "Offline mode" in result.output

    result = runner.invoke(app, ["narrate", str(path), "--offline", "--force"])
    assert result.exit_code == 1
    assert "cannot be combined" in result.output


def test_captions_and_timeline_commands(write_manifest, fake_provider, monkeypatch):
    monkeypatch.setattr(storyrig.narration, "default_provider", lambda name, config: fake_provider)
    path = write_manifest()

    for command in ("captions", "timeline"):
        result = runner.invoke(app, [command, str(path)])
        assert result.exit_code == 1
        assert "Run `storyrig narrate` first" in result.output

    out = path.parent / "custom"
    assert runner.invoke(app, ["narrate", str(path), "-o", str(out)]).exit_code == 0
    result = runner.invoke(app, ["captions", str(path), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert "Wrote 2 caption(s)" in result.output
    result = runner.invoke(app, ["timeline", str(path), "--output-dir", str(out)])
    assert result.exit_code == 0, result.output
    assert "3 scene(s), 2 caption(s), 1.80 s, 54 frames" in result.output
    for name in ("captions.srt", "captions.vtt", "captions.json", "timeline.json"):
        assert (out / name).is_file()
    assert len(fake_provider.requests) == 2
