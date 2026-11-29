# Storyrig reference

## Manifest

A production is one YAML file, by convention `production.yaml`, kept in the consuming project. Paths in it resolve relative to the manifest. Unknown keys are rejected.

```yaml
schema_version: 1
id: la-fall-heat            # letters, digits, hyphens, underscores
project: tiktoks            # optional label
video: {width: 1080, height: 1920, fps: 30}   # the defaults; also fit and background
narration:
  provider: elevenlabs
  voice: documentary        # a preset alias; `storyrig doctor` lists them
captions:
  preset: editorial         # or `compact`; or set max_line_chars / max_lines
scenes:
  - id: cover
    narration: October isn't fall here. It's one of the hottest months of the year.
    visual: slides/01-cover.png
    pause_after_s: 0.6
  - id: this-summer
    narration: On Sept. 9, it hit 99 at LAX.
    spoken_text: On September 9, it hit 99 at L-A-X.
    visual: slides/04-summer.png
    sources: ["NOAA, via the Regional Climate Centers' ACIS"]
    notes: Recheck after a data refresh.
  - id: beat
    duration_s: 0.8         # a silent scene: no narration, explicit length
```

| Scene field | Purpose |
| --- | --- |
| `id` | Unique. Names the scene's audio file and its entry in the timeline. |
| `narration` | The approved script text. Shown in captions. |
| `spoken_text` | Sent to the voice instead of `narration`, to fix pronunciation. Captions still show `narration`. |
| `display_text` | Explicit caption text, when it should differ from both. |
| `visual` | Path to the image, clip or `.html` page for this scene. Carried into the timeline and used by `render`. |
| `data` | JSON file handed to an `.html` visual. Not allowed with other visuals. |
| `fit` | `contain` (pad) or `cover` (crop) for this scene's visual in `render`. Defaults to `video.fit`, which defaults to `contain`. |
| `pause_after_s` | Silence after the scene. Half a second or so reads as a slide change. |
| `duration_s` | Length of a silent scene. Not allowed with `narration`. |
| `notes`, `sources` | Editorial record. Never spoken. |

Other `narration` keys: `voice_id` (explicit provider voice), `model`, `output_format`, `language_code`, `seed`, `settings`, `pronunciation_dictionaries`, `context`.

`context: adjacent` sends each scene's request the text of the narrated scenes before and after it, so separate takes sound like one read. The context is not spoken. It is off by default (`none`). Turning it on is a paid change: every scene gets a new cache key. With it on, editing one scene also re-synthesizes the scenes beside it. Propose it when the user hears a shift in tone between scenes, and show the dry run first.

## Writing the script

The model is a data story told one chart at a time: a cover that makes a claim worth arguing with, then a scene per chart.

- Open on the viewer's experience, then the claim. "If you're in LA and wondering why it still feels like summer, it's because it basically is."
- One chart, one point. Orient first ("Each bar is one day at LAX"), then give the finding.
- Move from the normal pattern, to the twist, to this year's numbers, to where it ranks, to why it felt that way.
- Say numbers the way people do. Lists of years or figures are fine when the chart shows them too.
- Use contractions and plain words. Read every line aloud.
- A scene of 25 to 60 words runs roughly 10 to 25 seconds. Very short scenes sound less natural when synthesized.
- Write abbreviations the way the publication styles them and put the pronunciation in `spoken_text`.

## Voices and configuration

A voice preset maps an alias to a provider voice ID and settings. Layers, later wins: built-in presets, user `config.yaml` (path shown by `storyrig doctor`), `storyrig.yaml` beside the manifest, then the manifest's `narration` block.

```yaml
# storyrig.yaml
voices:
  documentary:
    voice_id: your-voice-id
    settings: {stability: 0.7, similarity_boost: 0.8}
```

Changing a voice or its settings changes the cache key, so every scene is synthesized again. Only use voices the user is authorized to use.

`ELEVENLABS_API_KEY` is read from the environment, a `.env` beside the manifest, or a `.env` in the user config directory.

## Commands

| Command | Cost | Notes |
| --- | --- | --- |
| `storyrig doctor` | Free | Checks FFmpeg, the key, config and voices. |
| `storyrig new ID` | Free | Writes `ID/production.yaml` with placeholder narration to replace. Never overwrites. |
| `storyrig validate M` | Free | Schema check; warns about missing visuals. |
| `storyrig narrate M --dry-run` | Free | Per-scene cache status and billable characters. |
| `storyrig narrate M` | Paid on misses | One request per uncached scene. |
| `storyrig narrate M --offline` | Free | Fails if anything is uncached. |
| `storyrig narrate M --regenerate ID` | Paid | A new take for one scene. `--force` redoes all. |
| `storyrig narrate M --prune` | Free when cached | Also deletes scene files left by scenes removed from the manifest. Keeps approved takes. |
| `storyrig approve M [ID ...]` | Free | Locks the current takes (all narrated scenes by default). `--revoke` unlocks. |
| `storyrig narrate M --replace-approved` | Paid on misses | The only way to replace an approved take. Drops its approval. User's call. |
| `storyrig captions M` | Free | Needs a current narration. |
| `storyrig timeline M` | Free | Needs a current narration. |
| `storyrig capture M [ID ...]` | Free | Captures scenes whose visual is an `.html` page. Reuses current clips; `--force` recaptures. Needs `storyrig[capture]` and a browser. |
| `storyrig preview M` | Free | After `render`: one frame per scene with the platform's interface shaded, in `preview/`, plus `contact.png`. Warns when captions land under the interface. `--platform` picks from `safe_areas` in the config (built in: `tiktok`, measured on photo posts, not video). |
| `storyrig build M` | Paid on misses | `narrate`, `captions`, `timeline`, `capture` if needed, then `render` if any scene has a visual. `--offline` makes it free or fail. |
| `storyrig render M` | Free | Needs a current narration and a visual for every scene. Writes `video.mp4`. `--captions` burns captions in. |

All take `--output-dir DIR` (default `output/` beside the manifest). A failed command exits nonzero and says what to do next. If a request may have been billed but failed, Storyrig does not retry; tell the user rather than rerunning.

## Output files

```text
output/
├── scenes/<id>.mp3              provider audio per scene
├── scenes/<id>.alignment.json   character timing, seconds
├── narration.wav                all scenes and pauses, lossless; matches the timeline exactly
├── narration.mp3                the same, for listening and upload
├── narration.json               scene offsets in integer milliseconds
├── captions.srt / .vtt / .json  cues; the JSON has per-word timing
├── timeline.json                what a renderer reads
├── captures/<id>.mp4            from `capture`: one clip per HTML scene
├── video.mp4                    from `render`: one visual per scene, cut to the timeline
├── preview/<id>.png, contact.png  from `preview`: frames with the platform's interface shaded
├── approvals.json               takes the user approved; narrate will not replace them
└── build-report.json            settings, cache hits, usage, warnings
```

## Timeline

Times are integer milliseconds from the start of `narration.wav`. End frames are exclusive.

```json
{
  "video": {"width": 1080, "height": 1920, "fps": 30.0},
  "audio": {"file": "narration.mp3", "master": "narration.wav", "duration_ms": 41231},
  "duration_ms": 41231,
  "duration_frames": 1237,
  "scenes": [
    {
      "id": "hook", "kind": "narrated",
      "start_ms": 0, "end_ms": 7691, "audio_end_ms": 7291, "pause_after_ms": 400,
      "start_frame": 0, "end_frame": 231, "duration_frames": 231,
      "visual": "assets/la-map.png",
      "words": [{"text": "If", "start_ms": 0, "end_ms": 139}],
      "captions": [1, 2, 3]
    }
  ],
  "captions": [
    {"index": 1, "scene": "hook", "start_ms": 0, "end_ms": 1974,
     "lines": ["If you've spent a", "summer in Los Angeles,"],
     "start_frame": 0, "end_frame": 59, "words": []}
  ]
}
```

A scene's slot runs from `start_ms` to `end_ms` and includes the pause after it, so each scene ends exactly where the next begins. `audio_end_ms` is where its speech stops.

## Connecting a renderer

Give the renderer two things: `narration.wav` as the audio track, and each scene's start time as the moment its visual appears.

- **Slides or stills:** hold scene N's image from its `start_frame` to its `end_frame`. Bringing each slide up a fraction of a second before its line (0.25 s works) feels more natural than a cut exactly on the word.
- **Animated charts or maps:** start the scene's animation at `start_ms` and trigger each reveal at the `start_ms` of the word that names it.
- **Burned-in captions:** use `captions` from the timeline, or `captions.json` for word-by-word highlighting.

Keep the reader small: parse `timeline.json`, check `schema_version` is 1 and check the scene count matches the visuals. Do not copy Storyrig code into the project.

### Worked example: a slide-video pipeline

The `tiktoks` project renders one PNG per slide and already cut slides to recorded voice takes using a cue time per slide. Its Storyrig source is a short function that returns one take, `narration.wav`, with a cue at every scene's `start_ms / 1000`. Everything downstream (lead-in, loudness, encoding) was left alone:

```bash
storyrig narrate  content/stories/<slug>/production.yaml -o content/stories/<slug>/voice/storyrig
storyrig timeline content/stories/<slug>/production.yaml -o content/stories/<slug>/voice/storyrig
uv run tiktoks voiceover build --config content/stories/<slug>/voiceover.yaml --storyrig
```

That build stops if the script in the project's own config and the Storyrig narration differ, so the two cannot drift apart.

### No renderer: `storyrig render`

When one still or clip per scene is enough, `storyrig render` builds `video.mp4` itself. Stills are held; clips play at normal speed without their sound, holding the last frame if short and cut if long. A visual that is not the frame's shape is padded (`fit: contain`) or cropped (`fit: cover`), never stretched. The command checks the result with FFprobe and warns about every visual it padded, cropped, held or cut; pass those warnings on. Export visuals at the frame size (1080 × 1920 by default) to avoid them.

Burned-in captions are off unless the manifest sets `captions.burn_in: true` or the command gets `--captions`. The caption preset sets the look (`font`, `font_size`, `color`, `stroke_color`, `stroke_width`, `position`, `margin`); a manifest can override `font_size` and `position` under `captions`. `position` is the center of the caption block as a fraction of frame height from the top, 0.7 by default. Storyrig cannot see the visuals, so extract a frame and check the captions do not cover a chart, label or source line; leave a clear band for them when designing slides. A line too wide for the margins is reported, not shrunk.

### Animated HTML scenes

Set a scene's `visual` to an `.html` page in the project, and optionally `data` to a JSON file of the figures it draws. `storyrig capture` opens the page at the video's size and asks it for every frame.

```js
window.setup = ({ scene, video, data }) => { /* build the DOM once */ };
window.renderAt = (ms) => { /* draw the scene as it looks at ms */ };
```

`scene.words` is `[{text, start_ms, end_ms}]` in milliseconds from the scene's start; `scene.captions`, `scene.duration_ms` and `scene.audio_end_ms` use the same clock. `video` is `{width, height, fps}`.

Rules for the page:

- `renderAt(ms)` is a pure function of `ms`: same input, same picture. Compute every position, size, color and opacity from `ms` with easing functions. No CSS transitions or animations, no `setTimeout`, no `requestAnimationFrame`, no `Date.now()`.
- Find cue times by looking words up in `scene.words` ("the second time 'September' is said"), and throw an error if a cue word is missing, so an edited script fails loudly instead of drifting.
- Size the page to `video.width` × `video.height` with no scrollbars or margins.
- Use the project's own fonts, colors and layout numbers. Keep content inside the platform-safe area.
- Labels show real values from `data`. Do not animate a number through values the data does not contain unless it is plainly a count-up to a sourced figure.
- Load scripts and data from files beside the page, not from the network. After changing a file the page loads, run `storyrig capture --force`; only the page and its `data` file are tracked.

`render` refuses a missing or stale capture and names the scene; `build` captures first. `examples/motion-scene/` in the Storyrig repository is a complete page to copy from.

## Limits

- ElevenLabs is the only provider.
- Each scene is synthesized on its own, so tone can shift slightly between scenes. A new take of one scene (`--regenerate`) or `context: adjacent` is the fix.
- Word timing splits on spaces; languages written without spaces get one long word per phrase.
- `render` shows one visual per scene. It does not mix music, keep clip sound or add transitions. Burned-in captions show a whole cue at a time, with no word highlight.
