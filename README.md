# Storyrig

*Different stories. Same rig.*

Storyrig is an open-source, local-first production toolkit for narrated videos, data stories and visual explainers. It turns a script into speech, captions and a frame-accurate timeline, and caches every result so the same text is never paid for twice. It can also assemble the stills, clips or animated HTML scenes you supply into a video cut to that timeline.

It is not a video editor and it does not draw. Your project makes its own visuals, and can keep its own rendering pipeline.

## Status

Phases 1 to 4 (narration, captions, timeline, the agent skill and video assembly) are implemented, plus capture of animated HTML scenes. See [PLANNING.md](PLANNING.md) for the full roadmap.

| Command | Status |
| --- | --- |
| `storyrig doctor` | Available |
| `storyrig validate` | Available |
| `storyrig narrate` | Available |
| `storyrig approve` | Available |
| `storyrig captions` | Available |
| `storyrig timeline` | Available |
| `storyrig capture` | Available; needs the `capture` extra and a browser |
| `storyrig render` | Available |
| `storyrig preview` | Available |
| `storyrig build` | Available |
| `storyrig new` | Available |

## Requirements

- Python 3.11 or newer and [uv](https://docs.astral.sh/uv/)
- FFmpeg and FFprobe on your `PATH` (`brew install ffmpeg`)
- An ElevenLabs API key, needed only when synthesizing new audio
- For animated HTML scenes only: the `capture` extra (`uv tool install 'storyrig[capture] @ git+https://github.com/stiles/storyrig'`) and Google Chrome, or `playwright install chromium`

## Quickstart

```bash
# Install the CLI
uv tool install git+https://github.com/stiles/storyrig
# or, from a checkout you want to edit:  uv tool install --editable .

# Check tools, credentials and voice presets
storyrig doctor

# Provide your key (or put it in a .env file; see .env.example)
export ELEVENLABS_API_KEY=...

cd examples/narration-only
storyrig validate production.yaml
storyrig narrate production.yaml --dry-run   # free: shows what would be billed
storyrig narrate production.yaml             # paid on the first run only
storyrig narrate production.yaml             # all cached: no request, no cost
storyrig approve production.yaml             # lock the takes you have listened to
storyrig captions production.yaml            # SRT, WebVTT and word-level JSON
storyrig timeline production.yaml            # timeline.json for your renderer
storyrig render production.yaml              # video.mp4, if every scene has a visual
```

During development, use `uv run storyrig ...` from the checkout. Other Python projects can depend on a pinned Git revision of `git+https://github.com/stiles/storyrig`.

## The manifest

A production is described by a versioned YAML manifest. Paths resolve relative to the manifest, not the shell's working directory.

```yaml
schema_version: 1
id: coastal-weather
project: feellike-la
narration:
  provider: elevenlabs
  voice: documentary          # a preset alias; or set voice_id directly
scenes:
  - id: hook
    narration: Los Angeles can feel like two different cities on the same afternoon.
    visual: assets/la-map.png
    pause_after_s: 0.3
  - id: beat
    duration_s: 0.5           # a silent scene needs an explicit duration
  - id: outro
    narration: Explore the weather at FeelLikeLA.com.
    spoken_text: Explore the weather at Feel Like LA dot com.
    display_text: FeelLikeLA.com
    notes: Editorial notes and sources are never spoken.
    sources: [https://example.com/source]
```

Scene fields:

- `narration`: the approved script text. `spoken_text` optionally replaces it for synthesis, for pronunciation fixes; captions still show `narration`. `display_text` optionally sets the caption text explicitly.
- `pause_after_s`: silence after the scene. `duration_s`: length of a silent scene.
- `visual`: the still, clip or `.html` page for the scene. `fit` optionally overrides `video.fit` for it. `data` names a JSON file handed to an `.html` page.
- `notes`, `sources`: carried for your records.

Caption fields: `enabled`, `preset`, `max_line_chars`, `max_lines`, and for `render`: `burn_in`, `font_size` and `position`.

Narration fields: `provider`, `voice`, `voice_id`, `model`, `output_format`, `language_code`, `seed`, `settings`, `pronunciation_dictionaries` (a list of `{id, version_id}`) and `context` (see [Continuity between scenes](#continuity-between-scenes)). `video` defaults to 1080 × 1920 at 30 fps, with `fit: contain` and `background: "#000000"` (see [Render](#render)).

Unknown keys, duplicate scene IDs, invalid dimensions, negative pauses and unknown schema versions are rejected.

## Narration

```bash
storyrig narrate production.yaml [--output-dir DIR] [--dry-run] [--offline]
                                 [--force] [--regenerate SCENE_ID ...]
                                 [--replace-approved] [--prune]
```

Storyrig makes one request per narrated scene. Editing one scene regenerates only that scene.

- `--dry-run` lists each scene as cached or not, and totals the billable input characters. It makes no synthesis request. Storyrig reports characters, not dollars, because pricing depends on your plan.
- `--offline` uses only cached audio and fails clearly on a cache miss.
- `--force` regenerates every scene. `--regenerate SCENE_ID` regenerates one. Both are paid.
- `--prune` deletes files in `scenes/` left by scenes you removed from the manifest. Without it they are only reported. Approved takes are kept, and the cache is never touched.

### Continuity between scenes

Scenes are synthesized separately, so the voice can change pace or pitch at a scene boundary. Set `context: adjacent` under `narration` to send each request the text of the narrated scenes before and after it. The provider uses that text to shape the delivery and does not speak it.

```yaml
narration:
  voice: documentary
  context: adjacent
```

- It is off by default. Turning it on changes every scene's cache key, so the whole script is synthesized again. Turning it off returns to the earlier takes at no cost.
- With it on, editing a scene also re-synthesizes the scenes on either side, because their context changed. `--dry-run` shows exactly which.
- Silent scenes are skipped when finding a scene's neighbors. `spoken_text` is used where a scene has it.
- `--dry-run` counts only each scene's own characters. Check `character_cost` under `usage` in `build-report.json` to see what the provider charged.
- Support depends on the model. If the provider rejects the request, the command stops with its message.

Output is written to `output/` beside the manifest:

```text
output/
├── scenes/
│   ├── hook.mp3               # original provider audio, one file per scene
│   └── hook.alignment.json    # raw and normalized character timing, in seconds
├── narration.wav              # all scenes and pauses assembled, lossless
├── narration.mp3              # the same audio, encoded once
├── narration.json             # scene order, start and end offsets, pauses (integer ms)
├── approvals.json             # approved takes, once you run `storyrig approve`
└── build-report.json          # settings, hashes, cache hits, usage and warnings
```

`captions`, `timeline` and `render` add their own files to the same directory.

Each scene is decoded once to PCM and the scenes and pauses are joined in that form, so audio is never re-encoded scene by scene. Scene offsets come from the sample count of the decoded audio, never from an estimate of reading speed.

## Approving takes

```bash
storyrig approve production.yaml [SCENE_ID ...] [--revoke] [--output-dir DIR]
```

Once you have listened to a take and want to keep it, approve it. With no scene IDs, every narrated scene is approved. Approval is recorded in `approvals.json` in the output directory and makes no provider request.

After that, `narrate` refuses any run that would replace an approved take: an edit to that scene's text, a change of voice or settings, `--force` or `--regenerate`. It stops before making a request, and `--dry-run` warns about the same scenes. To go ahead, either revoke the approval (`--revoke`, with scene IDs or for all) or pass `--replace-approved` to `narrate`, which replaces the take and drops its approval so the new one must be approved again.

Approving needs a current narration, so what you approve is what is on disk. Scenes you have not approved stay freely editable. Keep `approvals.json` with the rest of the output if you commit it.

## Captions

```bash
storyrig captions production.yaml [--output-dir DIR]
```

Writes `captions.srt`, `captions.vtt` and `captions.json` from the narration already built. It makes no provider request. If the manifest has changed since `narrate` ran, it stops and asks you to run `narrate` again, so captions are never built from stale audio.

- Word timing comes from the provider's character alignment. Punctuation stays attached to its word. Nothing is interpolated.
- Each sentence gets its own cue. A sentence too long for one cue is split into even parts, preferring a break after a comma.
- Cues never overlap, never cross a scene boundary and never extend into a pause or past the scene's audio.
- `captions.json` lists every cue with its lines and per-word timing, for word-highlight renderers.

Presets control the shape. `editorial` (the default) is two lines of up to 32 characters; `compact` is one line of up to 18. Set `captions.preset` in the manifest, override with `captions.max_line_chars` and `captions.max_lines`, or define your own presets under `captions:` in config.

When a scene has `spoken_text` or `display_text`, captions show the written form in place of the spoken words. Matching words keep their own timing. A phrase that differs, such as "Feel Like LA dot com" shown as "FeelLikeLA.com", is timed as one unit across the spoken words it replaces, and the command warns you to review it.

## Timeline

```bash
storyrig timeline production.yaml [--output-dir DIR]
```

Writes `timeline.json`, a renderer-neutral description of the production with the narration as the master clock:

- For each scene: its slot (`start_ms` to `end_ms`, including the pause after it), `audio_end_ms`, frame numbers, the `visual` path from the manifest, word timing and the captions that belong to it.
- All caption cues with millisecond and frame positions.
- Video size and frame rate, total duration and the audio files.

Times are integer milliseconds. Frame numbers are computed from absolute positions as `floor(ms × fps / 1000 + 0.5)`, with exclusive end frames, so consecutive scenes always meet on the same frame and rounding never accumulates.

## Animated scenes

```bash
storyrig capture production.yaml [SCENE_ID ...] [--force] [--output-dir DIR]
```

A scene's `visual` can be an HTML page that draws the scene itself: a chart whose bars grow as they are named, a map that pans, a number that counts up. The page stays in your project and uses your own CSS, fonts and chart code. Storyrig's part is the clock.

The page defines one function, and optionally a second:

```js
// Required. Draw the scene exactly as it looks `ms` milliseconds after it starts.
window.renderAt = (ms) => { /* set attributes, redraw the canvas */ };

// Optional. Called once before the first frame.
window.setup = ({ scene, video, data }) => {
  // scene.words:    [{text, start_ms, end_ms}], from the scene's start
  // scene.captions: [{lines, start_ms, end_ms}]
  // scene.duration_ms, scene.audio_end_ms, scene.duration_frames, scene.text
  // video:          {width, height, fps}
  // data:           the scene's `data` JSON file, or null
};
```

`capture` opens the page in a headless browser at the video's size, asks for each frame of the scene by its exact time and screenshots it. The clip in `output/captures/` has exactly the scene's frame count, and `render` uses it in place of the page.

- **Draw from the time you are given.** `renderAt(ms)` must produce the same picture every time for the same `ms`. Compute positions and colors from `ms`; do not use CSS transitions, `setTimeout` or `requestAnimationFrame`, which run on the browser's clock, not the video's. It may return a promise, and Storyrig waits for it.
- **Cue from the words.** Look up when a word is spoken in `scene.words` and start the motion there. A new take of the narration then moves every cue with it. A hard-coded time goes stale.
- **A clip is reused** while its page, its data file and the scene's timing are unchanged. Storyrig cannot see other files the page loads (scripts, stylesheets, images), so after changing one of those, pass `--force`.
- `render` refuses to run against a missing or out-of-date capture, and `build` captures before it renders.
- Web fonts are awaited before the first frame. Pages are loaded from disk; anything they fetch from the network makes the result depend on the network.

[examples/motion-scene](examples/motion-scene/) is a working scene: two bar charts timed to their narration, in plain SVG and JavaScript.

## Render

```bash
storyrig render production.yaml [--output-dir DIR] [--captions | --no-captions]
```

Writes `video.mp4` (H.264 and AAC) from the narration already built and each scene's `visual`. It makes no provider request. Every scene needs a visual that exists; a scene without one stops the render with a list of what is missing.

- **Timing:** each scene is shown for exactly its frame count in the timeline, so scene changes land on the same frames `timeline.json` reports. `narration.wav` is the audio track.
- **HTML pages** are shown through their captured clip (see [Animated scenes](#animated-scenes)).
- **Stills** (PNG, JPEG, WebP) are held for the scene. **Clips** (MP4, MOV, WebM) play from their start at normal speed, without their own sound. A clip shorter than its scene holds its last frame; a longer one is cut at the scene's end. Both are reported as warnings. Nothing is sped up or slowed down.
- **Fit:** a visual that is not the frame's shape is padded with `video.background` (`fit: contain`, the default) or cropped to fill (`fit: cover`). Set `fit` under `video`, or on one scene. Either way the command tells you which visuals were affected. Nothing is stretched.
- **Checks:** the file is encoded beside its destination and inspected with FFprobe: size, frame rate, exact frame count, and audio length to within one frame or 50 ms, whichever is larger. Only then does it replace an existing `video.mp4`.

### Burned-in captions

Set `captions.burn_in: true` in the manifest, or pass `--captions`, to draw the caption cues into the picture. They appear and disappear on the frames the timeline gives for each cue. Without it, upload `captions.srt` or `captions.vtt` alongside the video.

The caption preset controls the look as well as the line lengths:

```yaml
# storyrig.yaml beside the manifest, or config.yaml
captions:
  editorial:
    font: fonts/YourFont-Bold.ttf   # absolute, or relative to the manifest or config folder
    font_size: 58                   # pixels; default is 3% of frame height
    color: "#FFFFFF"
    stroke_color: "#000000"
    stroke_width: 5                 # pixels; default is 9% of font_size
    position: 0.7                   # center of the block, as a fraction of height from the top
    margin: 0.08                    # clear space on each side, as a fraction of width
```

A manifest can override `font_size` and `position` under `captions` for one story. With no `font`, Storyrig uses the font built into Pillow. Only use fonts you are licensed to use.

Storyrig does not know what your visuals look like. The default position keeps captions above the lower fifth of the frame, which may sit on top of a chart; look at the video and move `position` to a clear band. A line too wide for the margins is drawn as is and reported, never shrunk: lower `max_line_chars` or `font_size`.

Captions are drawn with Pillow, so burn-in does not depend on how your FFmpeg was built.

## Safe-area preview

```bash
storyrig preview production.yaml [--platform tiktok] [--output-dir DIR]
```

`preview` pulls one frame per scene from the rendered `video.mp4` and shades the parts of the frame the platform's own interface covers. It writes `output/preview/<scene>.png` and `output/preview/contact.png`, a sheet of all of them. Each scene is sampled in the middle of its last caption, when an animated scene has drawn most of what it will draw, and that caption's box is outlined in yellow whether or not captions are burned in.

Captions that land under the interface are also reported as warnings, so the check works without anyone looking at the images. Run `render` first; `preview` refuses a video that no longer matches the timeline.

The one built-in platform is `tiktok`. Its boxes were measured on posted photo carousels; the video feed has not been measured, so treat them as a starting point. Add or correct platforms under `safe_areas:` in the user config or in `storyrig.yaml` beside the manifest, and set `defaults.platform` there to change the default:

```yaml
# storyrig.yaml
defaults:
  platform: tiktok
safe_areas:
  tiktok:
    reference: [1080, 1920]   # the frame size the boxes were measured on
    covered:
      - name: search bar
        box: [0, 0, 1080, 320]   # left, top, right, bottom
```

A platform defined in `storyrig.yaml` replaces the built-in one's `covered` list as a whole.

## Build and new

```bash
storyrig new ID [--dir DIR] [--template data-story]
storyrig build production.yaml [--output-dir DIR] [--offline] [--captions | --no-captions]
```

`new` writes a `production.yaml` to fill in, in a new folder named after the ID. Its narration is placeholder text; replace it before synthesizing. It never overwrites an existing manifest.

`build` runs `narrate`, `captions`, `timeline`, `capture` (when a scene has an `.html` visual) and `render` in order and stops at the first failure. It is paid for any scene not in the cache, exactly as `narrate` is, and prints the same per-scene plan first; use `storyrig narrate --dry-run` to see the cost without spending, or `--offline` to refuse new synthesis. The video is rendered when at least one scene has a visual and skipped for a narration-only manifest. Approved takes are protected as usual. `--force`, `--regenerate`, `--replace-approved` and `--prune` belong to `narrate`.

## Voices and configuration

A voice preset maps a readable alias to a provider voice ID and optional settings. Later layers override earlier ones:

1. Built-in presets shipped with the package
2. User config: `config.yaml` in the directory shown by `storyrig doctor`
3. Project config: `storyrig.yaml` beside the manifest
4. The manifest's own `narration` block

```yaml
# config.yaml or storyrig.yaml
voices:
  documentary:
    voice_id: your-voice-id
    model: eleven_multilingual_v2
    settings:
      stability: 0.7
      similarity_boost: 0.8
captions:
  bold:
    max_line_chars: 22
    max_lines: 2
```

Only use voices you are authorized to use.

### Credentials

`ELEVENLABS_API_KEY` is read from the environment, then from a `.env` file beside the manifest, then from a `.env` file in the user config directory. Never put the key in a manifest or config file. Storyrig does not write it to logs, cache entries or reports.

### Cache

Audio and alignment are stored together in a content-addressed cache keyed by provider, model, voice ID, exact spoken text, output format, synthesis settings, language, seed, pronunciation dictionary versions and any neighboring-scene context. Entries are verified on every read and are never evicted automatically. `storyrig doctor` shows the location; override it with `STORYRIG_CACHE_DIR` or `cache_dir` in config.

Only failures where the request certainly was not processed (rate limiting, connection refused) are retried, once. A timeout or server error mid-request may have been billed, so Storyrig stops and tells you rather than retrying.

## Using it from another project

Storyrig does not draw. A project makes its own visuals and keeps a `production.yaml` beside its story. If one still, clip or HTML scene per scene is enough, `storyrig render` assembles the video. A project with its own video pipeline reads `timeline.json` instead to learn when each scene starts.

- **Slides or stills:** hold each scene's image from its `start_frame` to its `end_frame`, with `narration.wav` as the audio track.
- **Animated charts or maps:** start each scene's animation at its `start_ms` and trigger reveals from the word timing.

The first consumer is a slide-video pipeline that already cut slides to recorded voice takes. Its Storyrig support is one small function that turns the timeline into a single take with a cue at each scene start; nothing else in that pipeline changed. [skills/storyrig/REFERENCE.md](skills/storyrig/REFERENCE.md#connecting-a-renderer) describes the pattern.

## Agent skill

[skills/storyrig/](skills/storyrig/) holds a portable skill that teaches a coding agent the workflow: inspect the project, propose a story, write and validate a manifest, get approval before any paid synthesis, then drive visuals from the timeline. It is two Markdown files, `SKILL.md` and `REFERENCE.md`, and needs the `storyrig` command installed.

Agents discover skills in different places, so install it for the one you use:

- **Claude Code:** link the folder into your personal skills, or into `.claude/skills/` in a project.

  ```bash
  ln -s "$(pwd)/skills/storyrig" ~/.claude/skills/storyrig
  ```

- **Other agents:** check the agent's documentation for where it loads skills or instructions. If it has no skill directory, reference `skills/storyrig/SKILL.md` from the project's agent instructions file, such as `AGENTS.md`.

Everything the skill describes can also be done by hand with the CLI.

## Python API

The CLI and the Python API call the same functions.

```python
from storyrig import (
    approve,
    build,
    narrate,
    new_production,
    plan_narration,
    render_video,
    write_captions,
    write_timeline,
)

plan = plan_narration("production.yaml")
print(plan.billable_characters)

report = narrate("production.yaml", offline=True)
approve("production.yaml")
write_captions("production.yaml")
write_timeline("production.yaml")
render_video("production.yaml")

build("production.yaml", offline=True)  # all four stages
```

## Development

```bash
uv sync
uv run pytest          # needs FFmpeg on PATH
uv run ruff check . && uv run ruff format --check .
```

Tests use mocked provider responses and make no paid requests. One opt-in live smoke test makes a single short paid request:

```bash
STORYRIG_LIVE_TEST=1 uv run pytest tests/test_live.py
```

The key is read from the environment or from a `.env` file at the repository root.

## Known limitations

- ElevenLabs is the only provider.
- Each scene is synthesized independently, so prosody can differ slightly across scene boundaries. `narration.context: adjacent` reduces this.
- Words are split on whitespace, so languages written without spaces produce one long word per phrase.
- `narration.mp3` carries a few tens of milliseconds of encoder padding at the end. `narration.wav` matches the timeline exactly.
- `render` does not mix music, keep a clip's own sound or add transitions. It holds or plays one visual per scene.
- `capture` takes about as long as the scene runs for a simple SVG page; heavier pages are slower. It has been tried on charts, not on maps.
- Burned-in captions show a whole cue at a time. There is no word-by-word highlight, background box or right-to-left shaping.
- The approval lock covers scene audio in the output directory it was recorded in. A scene that is not approved is replaced when it changes, and the replacement is listed in the build report warnings.

## License

[MIT](LICENSE)
