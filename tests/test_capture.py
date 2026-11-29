import json
import subprocess

import pytest
from typer.testing import CliRunner

from storyrig.build import build
from storyrig.capture import CaptureError, capture
from storyrig.cli import app
from storyrig.manifest import ManifestError, parse_manifest
from storyrig.narration import narrate
from storyrig.render import RenderError, render_video

pytest.importorskip("playwright")
runner = CliRunner()

MANIFEST = """
schema_version: 1
id: demo
video: {width: 180, height: 320, fps: 30}
narration:
  voice: test
scenes:
  - id: hook
    narration: Hello there.
    visual: scene.html
    data: scene.json
    pause_after_s: 0.3
  - id: outro
    narration: Goodbye.
    visual: a.png
"""

# Red until the word "there." is spoken, then the color from the data file.
PAGE = """<!doctype html>
<body style="margin:0"><script>
let cue, after;
window.setup = ({scene, data}) => {
  cue = scene.words.find((w) => w.text === "there.").start_ms;
  after = data.after;
  document.title = JSON.stringify(scene);
};
window.renderAt = (ms) => { document.body.style.background = ms < cue ? "red" : after; };
</script></body>
"""


@pytest.fixture(scope="module")
def browser_available():
    from playwright.sync_api import sync_playwright

    from storyrig.capture import _launch

    try:
        with sync_playwright() as playwright:
            _launch(playwright).close()
    except CaptureError as exc:
        pytest.skip(f"no browser to capture with: {exc}")


@pytest.fixture
def project(write_manifest, fake_provider, browser_available):
    path = write_manifest(MANIFEST)
    (path.parent / "scene.html").write_text(PAGE)
    (path.parent / "scene.json").write_text(json.dumps({"after": "blue"}))
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=green:s=180x320"]
    subprocess.run([*command, "-frames:v", "1", str(path.parent / "a.png")], check=True)
    narrate(path, provider=fake_provider)
    return path


def dominant(video, frame):
    command = ["ffmpeg", "-v", "error", "-i", str(video)]
    command += ["-vf", f"select=eq(n\\,{frame}),scale=1:1", "-frames:v", "1"]
    command += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    rgb = tuple(subprocess.run(command, capture_output=True, check=True).stdout[:3])
    return "rgb"[rgb.index(max(rgb))]


def test_capture_draws_each_frame_at_its_own_time(project):
    result = capture(project)
    # The scene is 600 ms of speech plus a 300 ms pause: 27 frames.
    assert result["captured"] == ["hook"] and result["frames"] == 27
    clip = project.parent / "output" / "captures" / "hook.mp4"
    # "there." starts at 300 ms, which is frame 9.
    assert [dominant(clip, n) for n in (0, 8, 9, 26)] == ["r", "r", "b", "b"]
    assert not [p for p in clip.parent.iterdir() if p.name.endswith(".tmp")]


def test_unchanged_scene_is_reused_and_a_changed_one_is_not(project):
    capture(project)
    assert capture(project) == {**capture(project), "captured": [], "reused": ["hook"]}
    assert capture(project, force=True)["captured"] == ["hook"]
    (project.parent / "scene.json").write_text(json.dumps({"after": "lime"}))
    assert capture(project)["captured"] == ["hook"]
    clip = project.parent / "output" / "captures" / "hook.mp4"
    assert dominant(clip, 26) == "g"


def test_render_uses_the_capture_and_refuses_a_stale_one(project):
    with pytest.raises(RenderError, match="scene 'hook'.*Run `storyrig capture` first"):
        render_video(project)
    capture(project)
    result = render_video(project)
    assert result["frames"] == 39 and result["warnings"] == []
    video = project.parent / "output" / "video.mp4"
    assert [dominant(video, n) for n in (8, 9, 26, 27)] == ["r", "b", "b", "g"]
    (project.parent / "scene.html").write_text(PAGE.replace('"red"', '"black"'))
    with pytest.raises(RenderError, match="no current capture"):
        render_video(project)


def test_build_captures_before_rendering(project):
    result = build(project, offline=True)
    assert result["stages"]["capture"]["captured"] == ["hook"]
    assert result["rendered"]
    assert build(project, offline=True)["stages"]["capture"]["reused"] == ["hook"]


def test_page_problems_are_reported_with_the_scene(project):
    page = project.parent / "scene.html"
    page.write_text("<!doctype html><body></body>")
    with pytest.raises(CaptureError, match="scene 'hook': scene.html does not define"):
        capture(project)
    page.write_text(PAGE.replace("ms < cue", "ms < missing.cue"))
    with pytest.raises(CaptureError, match="scene 'hook'.*missing"):
        capture(project)
    assert not (project.parent / "output" / "captures" / "hook.mp4").exists()
    (project.parent / "scene.json").write_text("{nope")
    with pytest.raises(CaptureError, match="scene.json is not valid JSON"):
        capture(project)
    with pytest.raises(CaptureError, match="Not an HTML scene in this manifest: outro"):
        capture(project, scenes=["outro"])


def test_data_needs_an_html_visual():
    scenes = [{"id": "a", "narration": "Hi.", "visual": "a.png", "data": "a.json"}]
    with pytest.raises(ManifestError, match="data is only for a scene whose visual is an .html"):
        parse_manifest({"schema_version": 1, "id": "demo", "scenes": scenes})


def test_cli_capture(project):
    result = runner.invoke(app, ["capture", str(project)])
    assert result.exit_code == 0, result.output
    assert "Captured 1 scene(s), 27 frame(s); 0 already current." in result.output
