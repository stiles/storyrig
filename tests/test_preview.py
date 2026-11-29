import pytest
from PIL import Image
from test_render import project  # noqa: F401
from typer.testing import CliRunner

from storyrig.cli import app
from storyrig.narration import NarrationError, narrate
from storyrig.preview import preview, sample_frame
from storyrig.render import RenderError
from storyrig.render import render_video as render

runner = CliRunner()

# The whole frame's bottom half, so every caption lands under it.
CONFIG = """
safe_areas:
  testapp:
    reference: [90, 160]
    covered:
      - name: top bar
        box: [0, 0, 90, 20]
      - name: bottom panel
        box: [0, 80, 90, 160]
"""


def test_preview_writes_one_frame_per_scene_and_a_contact_sheet(project):  # noqa: F811
    path = project()
    render(path)
    result = preview(path)
    out = path.parent / "output" / "preview"
    assert result["platform"] == "tiktok"
    assert [f["scene"] for f in result["frames"]] == ["hook", "gap", "outro"]
    assert {p.name for p in out.glob("*.png")} == {
        "hook.png",
        "gap.png",
        "outro.png",
        "contact.png",
    }
    image = Image.open(out / "gap.png")
    assert image.size == (180, 320)
    # The silent green scene is sampled at its middle; the search bar is shaded red.
    clear, shaded = image.getpixel((90, 150)), image.getpixel((90, 30))
    assert clear[1] > clear[0] and clear[1] > clear[2]
    assert shaded[0] > clear[0] + 30


def test_sample_frame_is_the_middle_of_the_last_caption():
    scene = {"id": "a", "start_frame": 10, "duration_frames": 40}
    captions = [
        {"scene": "a", "index": 1, "start_frame": 10, "end_frame": 20},
        {"scene": "a", "index": 2, "start_frame": 20, "end_frame": 31},
        {"scene": "b", "index": 3, "start_frame": 50, "end_frame": 60},
    ]
    assert sample_frame(scene, captions) == (25, captions[1])
    assert sample_frame(scene, []) == (29, None)


def test_preview_scales_zones_and_warns_about_covered_captions(project):  # noqa: F811
    path = project()
    (path.parent / "storyrig.yaml").write_text(CONFIG)
    render(path)
    result = preview(path, platform="testapp")
    assert result["zones"][1] == {"name": "bottom panel", "box": [0, 160, 180, 320]}
    assert len(result["warnings"]) == 1
    assert "2 of 2 caption(s) run under testapp's bottom panel" in result["warnings"][0]


def test_preview_refuses_a_missing_or_stale_video(project, fake_provider):  # noqa: F811
    path = project()
    with pytest.raises(NarrationError, match="storyrig render"):
        preview(path)
    render(path)
    path.write_text(path.read_text().replace("duration_s: 0.5", "duration_s: 0.9"))
    narrate(path, provider=fake_provider)
    with pytest.raises(RenderError, match="does not match the current timeline"):
        preview(path)


def test_preview_cli_rejects_an_unknown_platform(project):  # noqa: F811
    path = project()
    render(path)
    result = runner.invoke(app, ["preview", str(path), "--platform", "nope"])
    assert result.exit_code == 1 and "Unknown platform 'nope'" in result.output
    result = runner.invoke(app, ["preview", str(path)])
    assert result.exit_code == 0 and "contact.png" in result.output
