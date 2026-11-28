# Storyrig

*Different stories. Same rig.*

Storyrig is an open-source, local-first production toolkit for narrated videos, data stories and visual explainers. This first release is a narration and timing toolkit: it turns a script into speech with character-level timing, and caches every result so the same text is never paid for twice.

It is not a video editor. Your project keeps its own visuals and rendering pipeline.

## Status

Phase 1 (narration MVP) is implemented. See [PLANNING.md](PLANNING.md) for the full roadmap.

| Command | Status |
| --- | --- |
| `storyrig doctor` | Available |
| `storyrig validate` | Available |
| `storyrig narrate` | Available |
| `storyrig captions`, `timeline` | Planned (Phase 2) |
| `storyrig render`, `build`, `new` | Planned (Phase 4) |

## Requirements

- Python 3.11 or newer and [uv](https://docs.astral.sh/uv/)
- FFmpeg and FFprobe on your `PATH` (`brew install ffmpeg`)
- An ElevenLabs API key, needed only when synthesizing new audio

## Quickstart

```bash
# Install the CLI from a checkout
uv tool install .

# Check tools, credentials and voice presets
storyrig doctor

# Provide your key (or put it in a .env file; see .env.example)
export ELEVENLABS_API_KEY=...

cd examples/narration-only
storyrig validate production.yaml
storyrig narrate production.yaml --dry-run   # free: shows what would be billed
storyrig narrate production.yaml             # paid on the first run only
storyrig narrate production.yaml             # all cached: no request, no cost
```

During development, use `uv run storyrig ...` from the checkout. Other Python projects can depend on a pinned Git revision.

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

- `narration`: the approved script text. `spoken_text` optionally replaces it for synthesis, for pronunciation fixes. `display_text` is reserved for captions.
- `pause_after_s`: silence after the scene. `duration_s`: length of a silent scene.
- `visual`, `notes`, `sources`: carried for your renderer and your records.

Narration fields: `provider`, `voice`, `voice_id`, `model`, `output_format`, `language_code`, `seed`, `settings` and `pronunciation_dictionaries` (a list of `{id, version_id}`). `video` defaults to 1080 × 1920 at 30 fps.

Unknown keys, duplicate scene IDs, invalid dimensions, negative pauses and unknown schema versions are rejected.

## Narration

```bash
storyrig narrate production.yaml [--output-dir DIR] [--dry-run] [--offline]
                                 [--force] [--regenerate SCENE_ID ...]
```

Storyrig makes one request per narrated scene. Editing one scene regenerates only that scene.

- `--dry-run` lists each scene as cached or not, and totals the billable input characters. It makes no synthesis request. Storyrig reports characters, not dollars, because pricing depends on your plan.
- `--offline` uses only cached audio and fails clearly on a cache miss.
- `--force` regenerates every scene. `--regenerate SCENE_ID` regenerates one. Both are paid.

Output is written to `output/` beside the manifest:

```text
output/
├── scenes/
│   ├── hook.mp3               # original provider audio, one file per scene
│   └── hook.alignment.json    # raw and normalized character timing, in seconds
├── narration.json             # scene order, start offsets, durations and pauses (integer ms)
└── build-report.json          # settings, hashes, cache hits, usage and warnings
```

Scene durations come from the actual audio as measured by FFprobe, never from an estimate. A combined `narration.mp3`, captions and `timeline.json` arrive in Phase 2.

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
      stability: 0.5
      speed: 1.0
```

Only use voices you are authorized to use.

### Credentials

`ELEVENLABS_API_KEY` is read from the environment, then from a `.env` file beside the manifest, then from a `.env` file in the user config directory. Never put the key in a manifest or config file. Storyrig does not write it to logs, cache entries or reports.

### Cache

Audio and alignment are stored together in a content-addressed cache keyed by provider, model, voice ID, exact spoken text, output format, synthesis settings, language, seed and pronunciation dictionary versions. Entries are verified on every read and are never evicted automatically. `storyrig doctor` shows the location; override it with `STORYRIG_CACHE_DIR` or `cache_dir` in config.

Only failures where the request certainly was not processed (rate limiting, connection refused) are retried, once. A timeout or server error mid-request may have been billed, so Storyrig stops and tells you rather than retrying.

## Python API

The CLI and the Python API call the same functions.

```python
from storyrig import load_manifest, narrate, plan_narration

plan = plan_narration("production.yaml")
print(plan.billable_characters)

report = narrate("production.yaml", offline=True)
```

## Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

Tests use mocked provider responses and make no paid requests. One opt-in live smoke test makes a single short paid request:

```bash
STORYRIG_LIVE_TEST=1 uv run pytest tests/test_live.py
```

The key is read from the environment or from a `.env` file at the repository root.

## Known limitations

- ElevenLabs is the only provider.
- Each scene is synthesized independently, so prosody can differ slightly across scene boundaries.
- No combined audio file, word timings, captions or timeline yet (Phase 2).
- Output files from scenes removed from a manifest are reported but not deleted.
- There is no approval lock on outputs yet. A changed scene replaces its output file, and the replacement is listed in the build report warnings.

## License

[MIT](LICENSE)
