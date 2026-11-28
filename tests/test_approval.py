import json

import pytest
from conftest import MANIFEST
from typer.testing import CliRunner

from storyrig.approval import approve, load_approvals
from storyrig.cli import app
from storyrig.narration import NarrationError, narrate

runner = CliRunner()


@pytest.fixture
def built(write_manifest, fake_provider):
    path = write_manifest()
    narrate(path, provider=fake_provider)
    return path


def edit(write_manifest, old="Goodbye.", new="Farewell."):
    return write_manifest(MANIFEST.replace(old, new))


def test_approve_requires_a_current_narration(write_manifest, built):
    with pytest.raises(NarrationError, match="manifest has changed"):
        approve(edit(write_manifest))


def test_approve_all_then_repeat_is_a_no_op(built):
    result = approve(built)
    assert result["changed"] == ["hook", "outro"]  # the silent scene has no take
    out = built.parent / "output"
    before = (out / "approvals.json").read_bytes()
    assert approve(built)["changed"] == []
    assert (out / "approvals.json").read_bytes() == before
    entry = json.loads(before)["scenes"]["hook"]
    assert entry["files"] == ["scenes/hook.pcm", "scenes/hook.alignment.json"]
    assert len(entry["audio_sha256"]) == 64


def test_unknown_and_silent_scenes_cannot_be_approved(built):
    with pytest.raises(NarrationError, match="unknown or silent scene.*gap"):
        approve(built, scenes=["gap"])


def test_unchanged_rebuild_with_approvals_is_allowed(built, fake_provider):
    approve(built)
    report = narrate(built, offline=True)
    assert report["approved"] == ["hook", "outro"]
    assert report["warnings"] == []


def test_editing_an_approved_scene_is_refused_before_any_request(
    write_manifest, built, fake_provider
):
    approve(built)
    path = edit(write_manifest)
    out = path.parent / "output"
    audio = (out / "scenes" / "outro.pcm").read_bytes()
    with pytest.raises(NarrationError, match="approved take of: outro.*--replace-approved"):
        narrate(path, provider=fake_provider)
    assert len(fake_provider.requests) == 2  # nothing new was synthesized
    assert (out / "scenes" / "outro.pcm").read_bytes() == audio


def test_unapproved_scenes_stay_editable(write_manifest, built, fake_provider):
    approve(built, scenes=["hook"])
    report = narrate(edit(write_manifest), provider=fake_provider)
    assert report["approved"] == ["hook"]


@pytest.mark.parametrize("options", [{"force": True}, {"regenerate": ["hook"]}])
def test_regenerating_an_approved_scene_is_refused(built, fake_provider, options):
    approve(built)
    with pytest.raises(NarrationError, match="approved take of: hook"):
        narrate(built, provider=fake_provider, **options)
    assert len(fake_provider.requests) == 2


def test_replace_approved_replaces_and_drops_only_that_approval(
    write_manifest, built, fake_provider
):
    approve(built)
    path = edit(write_manifest)
    report = narrate(path, provider=fake_provider, replace_approved=True)
    assert report["approved"] == ["hook"]
    assert any("outro" in w and "approval was dropped" in w for w in report["warnings"])
    assert sorted(load_approvals(path.parent / "output")) == ["hook"]


def test_revoke_unlocks_and_removes_the_file_when_empty(write_manifest, built, fake_provider):
    approve(built)
    assert approve(built, scenes=["outro"], revoke=True)["approved"] == ["hook"]
    narrate(edit(write_manifest), provider=fake_provider)
    with pytest.raises(NarrationError, match="nothing to revoke: outro"):
        approve(built, scenes=["outro"], revoke=True)
    # Revoking does not need a current narration.
    assert approve(built, revoke=True)["approved"] == []
    assert not (built.parent / "output" / "approvals.json").exists()


def test_approved_scene_removed_from_the_manifest_is_reported(write_manifest, built, fake_provider):
    approve(built)
    path = write_manifest(MANIFEST.replace("  - id: outro\n    narration: Goodbye.\n", ""))
    report = narrate(path, provider=fake_provider)
    assert "approved scene 'outro' is no longer in the manifest" in report["warnings"]
    assert report["approved"] == ["hook"]
    assert sorted(load_approvals(path.parent / "output")) == ["hook", "outro"]


def test_a_damaged_approvals_file_blocks_instead_of_unlocking(built, fake_provider):
    approve(built)
    (built.parent / "output" / "approvals.json").write_text("{not json")
    with pytest.raises(NarrationError, match="damaged"):
        narrate(built, provider=fake_provider, force=True)
    assert len(fake_provider.requests) == 2


def test_cli_approve_dry_run_warning_and_refusal(write_manifest, built):
    result = runner.invoke(app, ["approve", str(built), "hook"])
    assert result.exit_code == 0, result.output
    assert "Approved: hook. 1 scene(s) now approved." in result.output

    path = edit(write_manifest, "Hello there.", "Hi there.")
    result = runner.invoke(app, ["narrate", str(path), "--dry-run"])
    assert result.exit_code == 0
    assert "scene 'hook' has an approved take" in result.output

    result = runner.invoke(app, ["narrate", str(path), "--offline"])
    assert result.exit_code == 1
    assert "--replace-approved" in result.output

    result = runner.invoke(app, ["approve", str(built), "--revoke"])
    assert "Revoked: hook. 0 scene(s) now approved." in result.output
