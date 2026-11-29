import subprocess

import pytest
from typer.testing import CliRunner

from storyrig.cli import app
from storyrig.narration import NarrationError, narrate
from storyrig.render import RenderError, probe
from storyrig.render import render_video as render

runner = CliRunner()

RENDER_MANIFEST = """
schema_version: 1
id: demo
video: {{width: 180, height: 320, fps: 30{video}}}
narration:
  voice: test
scenes:
  - id: hook
    narration: Hello there.
    visual: {hook}
    pause_after_s: 0.3
  - id: gap
    duration_s: 0.5
    visual: {gap}
  - id: outro
    narration: Goodbye.
    visual: {outro}
"""


def make_visual(path, *, size="180x320", color="red", seconds=None):
    """A tiny synthetic still or clip, made with FFmpeg."""
    source = f"color=c={color}:s={size}:r=30"
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source]
    command += ["-t", str(seconds), "-pix_fmt", "yuv420p"] if seconds else ["-frames:v", "1"]
    subprocess.run([*command, str(path)], check=True)
    return path.name


@pytest.fixture
def project(write_manifest, fake_provider):
    def _build(video="", **visuals):
        names = {"hook": "a.png", "gap": "b.png", "outro": "c.png", **visuals}
        path = write_manifest(RENDER_MANIFEST.format(video=video, **names))
        make_visual(path.parent / "a.png", color="red")
        make_visual(path.parent / "b.png", color="green")
        make_visual(path.parent / "c.png", color="blue")
        narrate(path, provider=fake_provider)
        return path

    return _build


def frame_color(video, frame):
    """Average RGB of one frame."""
    command = ["ffmpeg", "-v", "error", "-i", str(video)]
    command += ["-vf", f"select=eq(n\\,{frame}),scale=1:1", "-frames:v", "1"]
    command += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    return tuple(subprocess.run(command, capture_output=True, check=True).stdout[:3])


def dominant(rgb):
    return "rgb"[rgb.index(max(rgb))]


def test_render_matches_the_timeline_frame_for_frame(project):
    path = project()
    result = render(path)
    video = path.parent / "output" / "video.mp4"
    # 600 ms + 300 ms pause, 500 ms silent, 400 ms: 1800 ms is 54 frames at 30 fps.
    assert (result["width"], result["height"], result["frames"]) == (180, 320, 54)
    assert result["scenes"] == 3 and result["warnings"] == []
    assert abs(result["audio_duration_ms"] - 1800) <= 50
    streams = {s["codec_type"]: s for s in probe(video)["streams"]}
    assert streams["video"]["codec_name"] == "h264" and streams["video"]["pix_fmt"] == "yuv420p"
    assert streams["audio"]["codec_name"] == "aac"
    # Scene changes land on the timeline's frames: 0-26 hook, 27-41 gap, 42-53 outro.
    colors = [dominant(frame_color(video, n)) for n in (0, 26, 27, 41, 42, 53)]
    assert colors == ["r", "r", "g", "g", "b", "b"]
    assert not [p for p in video.parent.iterdir() if p.name.endswith(".tmp")]


def test_render_needs_a_current_narration(project, write_manifest):
    path = project()
    path.write_text(path.read_text().replace("Goodbye.", "Farewell."))
    with pytest.raises(NarrationError, match="manifest has changed"):
        render(path)


def test_missing_and_absent_visuals_are_listed_together(write_manifest, fake_provider):
    text = RENDER_MANIFEST.format(video="", hook="nope.png", gap="b.txt", outro="c.png")
    path = write_manifest(text.replace("    visual: c.png\n", ""))
    (path.parent / "b.txt").write_text("not a picture")
    narrate(path, provider=fake_provider)
    with pytest.raises(RenderError) as excinfo:
        render(path)
    message = str(excinfo.value)
    assert "scene 'hook': visual not found: nope.png" in message
    assert "scene 'gap': unsupported visual type '.txt'" in message
    assert "scene 'outro' has no visual" in message
    assert not (path.parent / "output" / "video.mp4").exists()


def test_contain_pads_and_cover_crops_and_both_are_reported(project):
    path = project()
    make_visual(path.parent / "a.png", size="320x180", color="red")  # landscape
    result = render(path)
    assert any("scene 'hook'" in w and "padded to fit" in w for w in result["warnings"])
    video = path.parent / "output" / "video.mp4"
    padded = frame_color(video, 0)

    path = project(video=", fit: cover")
    make_visual(path.parent / "a.png", size="320x180", color="red")
    result = render(path)
    assert any("scene 'hook'" in w and "cropped to fill" in w for w in result["warnings"])
    filled = frame_color(video, 0)
    assert filled[0] > 200 and padded[0] < filled[0] / 2  # black bars darken the average


def test_short_clip_holds_its_last_frame_and_long_clip_is_cut(project):
    path = project(hook="a.mp4", outro="c.mp4")
    make_visual(path.parent / "a.mp4", color="red", seconds=0.2)  # scene runs 0.9 s
    make_visual(path.parent / "c.mp4", color="blue", seconds=2)  # scene runs 0.4 s
    result = render(path)
    assert result["frames"] == 54
    assert any("scene 'hook'" in w and "last frame is held" in w for w in result["warnings"])
    assert any("scene 'outro'" in w and "end of the clip is cut" in w for w in result["warnings"])
    video = path.parent / "output" / "video.mp4"
    assert [dominant(frame_color(video, n)) for n in (26, 27, 53)] == ["r", "g", "b"]


def test_odd_frame_size_is_refused(project):
    path = project(video="")
    path.write_text(path.read_text().replace("width: 180", "width: 181"))
    narrate(path, offline=True)
    with pytest.raises(RenderError, match="must be even"):
        render(path)


def test_a_failed_render_keeps_the_previous_video(project, monkeypatch):
    path = project()
    render(path)
    video = path.parent / "output" / "video.mp4"
    before = video.read_bytes()

    def fail(*args, **kwargs):
        raise RenderError("The rendered video failed its checks: 53 frames, expected 54.")

    monkeypatch.setattr("storyrig.render.check_video", fail)
    with pytest.raises(RenderError, match="failed its checks"):
        render(path)
    assert video.read_bytes() == before
    assert not [p for p in video.parent.iterdir() if p.name.endswith(".tmp")]


def test_cli_render_reports_the_checked_file(project):
    path = project()
    result = runner.invoke(app, ["render", str(path)])
    assert result.exit_code == 0, result.output
    assert "180 × 320 at 30 fps, 54 frames, 1.80 s, 3 scene(s), 0 caption" in result.output
    report = (path.parent / "output" / "build-report.json").read_text()
    assert '"render"' in report


def caption_pixels(video, frame, look):
    """Count near-white pixels in the caption strip of one frame."""
    from PIL import Image

    command = ["ffmpeg", "-v", "error", "-i", str(video)]
    command += ["-vf", f"select=eq(n\\,{frame})", "-frames:v", "1"]
    command += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    data = subprocess.run(command, capture_output=True, check=True).stdout
    image = Image.frombytes("RGB", (180, 320), data)
    center = round(320 * look["position"])
    strip = image.crop((0, center - 20, 180, center + 20))
    raw = strip.tobytes()
    return sum(1 for i in range(0, len(raw), 3) if min(raw[i : i + 3]) > 200)


def test_burned_captions_appear_only_while_their_cue_runs(project):
    path = project()
    result = render(path, burn_captions=True)
    assert result["captions_burned_in"] == 2 and result["frames"] == 54
    look = result["caption_look"]
    assert look["font"] == "built-in" and look["font_size"] == 10
    video = path.parent / "output" / "video.mp4"
    # "Hello there." runs 0 to 600 ms (frames 0-17); the pause and the silent
    # scene follow; "Goodbye." starts at 1400 ms (frame 42).
    assert caption_pixels(video, 5, look) > 20
    assert caption_pixels(video, 17, look) > 20
    assert caption_pixels(video, 18, look) == 0
    assert caption_pixels(video, 41, look) == 0
    assert caption_pixels(video, 42, look) > 20

    assert render(path)["captions_burned_in"] == 0  # off unless asked for
    assert caption_pixels(video, 5, look) == 0


def test_burn_in_follows_the_manifest_and_the_preset_look(project, isolated_environment):
    path = project()
    path.write_text(
        path.read_text().replace(
            "narration:\n  voice", "captions: {burn_in: true, preset: big}\nnarration:\n  voice", 1
        )
    )
    (path.parent / "storyrig.yaml").write_text(
        "captions:\n  big: {max_line_chars: 32, max_lines: 2, font_size: 40, position: 0.3}\n"
    )
    narrate(path, offline=True)
    result = render(path)
    assert result["captions_burned_in"] == 2
    assert result["caption_look"]["font_size"] == 40 and result["caption_look"]["position"] == 0.3
    # 40 px type cannot fit a 180 px frame, and that is reported, not shrunk.
    assert any("wider than the frame's margins" in w for w in result["warnings"])
    assert caption_pixels(path.parent / "output" / "video.mp4", 5, result["caption_look"]) > 100

    path.write_text(
        path.read_text().replace("preset: big", "preset: big, font_size: 12, position: 0.5")
    )
    narrate(path, offline=True)
    look = render(path)["caption_look"]
    assert (look["font_size"], look["position"]) == (12, 0.5)  # the manifest wins


def test_burn_in_problems_are_actionable(project):
    path = project()
    (path.parent / "storyrig.yaml").write_text(
        "captions:\n  editorial: {font: fonts/missing.ttf}\n"
    )
    with pytest.raises(NarrationError, match="font not found: fonts/missing.ttf"):
        render(path, burn_captions=True)
    (path.parent / "storyrig.yaml").write_text("captions:\n  editorial: {color: white}\n")
    with pytest.raises(NarrationError, match="color must be a color like #FFFFFF"):
        render(path, burn_captions=True)
    (path.parent / "storyrig.yaml").unlink()
    path.write_text(
        path.read_text().replace(
            "narration:\n  voice", "captions: {enabled: false}\nnarration:\n  voice", 1
        )
    )
    narrate(path, offline=True)
    with pytest.raises(RenderError, match="Captions are disabled"):
        render(path, burn_captions=True)
