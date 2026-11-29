# Storyrig

*Different stories. Same rig.*

## Project overview

Storyrig is an open-source, local-first production toolkit for narrated videos, data stories and visual explainers. It provides reusable infrastructure for speech synthesis, captions, timing, audio processing and video assembly, with an agent skill that makes those capabilities available across independent projects.

Initial consumers are the `tiktoks` geography quiz repository, WhatMyLA.com and FeelLikeLA.com. The subject and visual identity change; the production infrastructure stays the same.

The initial release is a narration and timing toolkit, not a complete video editor.

## Guiding principles

- Narration first, not narration only. ElevenLabs is the initial provider, not the architecture.
- Vertical by default, not by definition. Default to 1080 × 1920 at 30 fps, but allow other formats.
- Agent-friendly, not agent-dependent. Every command must work without an LLM.
- Bring your own visuals. Existing projects retain their rendering pipelines.
- Local first. No hosted service, database or web interface in the MVP.
- Reuse generated assets. Avoid unnecessary paid API requests.
- Preserve editorial control. Never invent data, alter approved narration silently or publish automatically.
- Prefer small, tested modules and conventional terminology over elaborate abstractions.

## Architecture

Storyrig has three layers:

1. A Python package and CLI containing deterministic production tools.
2. A portable `SKILL.md` describing how coding agents should use those tools.
3. Independent productions living in their respective project repositories, with manifests and assets owned by those projects.

The CLI and Python API should expose the same underlying functions. Do not require consumers to copy source code into their repositories.

### Technology choices

- Python 3.11+ and uv for packaging and dependencies.
- Typer for the CLI, Pydantic for validation and PyYAML for manifests.
- ElevenLabs Python SDK for speech synthesis with timestamps.
- FFmpeg and FFprobe for media processing and inspection.
- Pillow for drawing burned-in captions, because FFmpeg's text filters are missing from many builds.
- pytest for tests, Ruff for linting and formatting.
- GitHub Actions for CI with no paid API calls by default.
- Defer Remotion or other visual rendering frameworks until the existing quiz pipeline has been inspected.

### Repository layout

```text
storyrig/
├── README.md
├── AGENTS.md
├── planning.md
├── pyproject.toml
├── uv.lock
├── .env.example
├── .gitignore
├── src/storyrig/
│   ├── cli.py
│   ├── config.py
│   ├── manifest.py
│   ├── narration.py
│   ├── providers/
│   │   ├── base.py
│   │   └── elevenlabs.py
│   ├── alignment.py
│   ├── captions.py
│   ├── cache.py
│   ├── timeline.py
│   ├── audio.py
│   ├── render.py
│   └── validate.py
├── presets/
│   ├── voices.yaml
│   ├── captions.yaml
│   └── video.yaml
├── skills/storyrig/SKILL.md
├── examples/
│   ├── narration-only/
│   ├── geography-quiz/
│   └── data-story/
└── tests/
```

Only create modules as their functionality is implemented. Package built-in presets as installable resources rather than relying on the repository working directory.

## Production manifest

Use a versioned YAML manifest as the contract between the agent, CLI and consuming project. Paths resolve relative to the manifest, not the shell working directory.

```yaml
schema_version: 1
id: coastal-weather
project: feellike-la
video:
  width: 1080
  height: 1920
  fps: 30
narration:
  provider: elevenlabs
  voice: documentary
  model: eleven_multilingual_v2
captions:
  enabled: true
  preset: editorial
scenes:
  - id: hook
    narration: Los Angeles can feel like two different cities on the same afternoon.
    visual: assets/la-map.png
    pause_after_s: 0.3
  - id: explanation
    narration: The ocean helps moderate temperatures along the coast.
    visual: assets/temperature.mp4
  - id: outro
    narration: Explore the weather at Feel Like LA dot com.
    visual: assets/outro.png
```

This is illustrative copy, not a researched or approved story. Visual assets are optional for narration-only builds. Scene IDs must be unique. Reject invalid dimensions, negative pauses and unknown schema versions. Allow project-specific presets and explicit overrides. Keep source references and editorial notes separate from spoken text. Support an optional display-text override for captions when spoken forms differ from written numbers or abbreviations.

## CLI specification

```bash
storyrig doctor
storyrig new coastal-weather --template explainer
storyrig validate production.yaml
storyrig narrate production.yaml
storyrig captions production.yaml
storyrig timeline production.yaml
storyrig render production.yaml
storyrig build production.yaml
```

MVP commands: `doctor`, `validate`, `narrate`, `captions` and `timeline`. Add scaffolding, rendering and full builds after the core is stable. Commands should accept an explicit manifest path, output directory and appropriate `--force` and `--offline` options. Provide a dry-run or cost preview for narration that reports cache misses and billable input characters without making a synthesis request. Do not promise exact dollar estimates unless current provider pricing is known.

Install locally with `uv tool install .` from the Storyrig checkout. During development use `uv run storyrig`. Other Python projects can depend on a pinned Git revision or released package.

## Narration and alignment

Implement a provider interface that accepts text, voice configuration and model settings and returns audio plus normalized timing metadata. Start with ElevenLabs' timestamp-capable text-to-speech endpoint. Verify the current SDK signature and supported models before implementation; the example model is a provisional default.

Use one request per narrated scene initially. This enables inexpensive partial revisions and explicit scene boundaries, but may introduce prosody differences between scenes. Evaluate whole-script generation or provider context parameters later. Preserve original and normalized provider alignment when available. Derive word timings from the returned character arrays; validate lengths, ordering and bounds. Do not silently fabricate missing timestamps. Use actual decoded audio duration from FFprobe, not estimated reading speed, to construct scene offsets. Insert explicit pauses and account for them in both the audio and timeline.

Keep original provider audio and use a consistent PCM intermediate for assembly to avoid repeated lossy encoding. Preserve approved audio on subsequent builds. Provide explicit regeneration controls. Support pronunciation dictionaries where the chosen model supports them; otherwise allow an explicit spoken-text override. Voice cloning is optional and must use authorized voices only.

### Credentials and configuration

Read `ELEVENLABS_API_KEY` from the environment or a user-local dotenv file. Never put secrets in manifests, logs, cache keys or committed files. Provide `.env.example`. Store user configuration under the platform-appropriate config directory, with project overrides. Voice presets map readable aliases to actual provider voice IDs and synthesis settings. Missing credentials or voice IDs should produce actionable errors.

### Caching and costs

Use a content-addressed cache keyed by canonical serialization of provider, model, voice ID, exact spoken text, output format, synthesis settings, pronunciation dictionary versions and any context that affects synthesis. Include a cache schema version. Store audio and alignment together; write atomically and validate cache hits. Use a user-local cache directory with configurable override. Do not include secrets. Do not automatically evict approved production artifacts. Offline mode must fail clearly on a cache miss. Retry transient errors conservatively; avoid blind retries of ambiguous paid requests. Record usage metadata when available.

## Captions and timeline

Generate word-level JSON, SRT and WebVTT from alignment. Use readable phrase boundaries, configurable line lengths and maximum lines, with no overlapping cues. Keep display text distinct from spoken text when needed; require explicit mapping or review if alignment cannot be preserved. Export optional word-highlight metadata for custom renderers.

The narration is the master clock. Produce a versioned timeline JSON with scene IDs, start/end times, pauses, asset references and word/caption timing. Use integer milliseconds internally and document rounding rules when converting to frames. Never accumulate independent rounding errors across scenes. Allow silent scenes with explicit durations. For future rendering, support explicit visual fit policies rather than silently cropping or speeding up footage.

## Output contract

```text
output/
├── narration.mp3
├── narration.json
├── scenes/
├── captions.srt
├── captions.vtt
├── captions.json
├── timeline.json
├── build-report.json
└── video.mp4             # Later rendering phase
```

The build report records manifest version, tool version, provider/model settings, input hashes, cache hits, durations, warnings and generated files. Keep credentials out. Intermediate artifacts must be useful independently of the renderer. Use atomic writes where practical and return nonzero exit codes for failed stages. Do not overwrite approved outputs silently.

## Agent skill

Ship a portable `skills/storyrig/SKILL.md` with frontmatter naming the skill and describing when to use it. Document installation/discovery separately for each supported coding agent; do not assume all agents use the same skill directory.

The skill should instruct the agent to:

1. Inspect the consumer project's data, sources, assets and existing video pipeline.
2. Propose a story, duration and scene outline; write for the ear rather than the page.
3. Prepare and validate a manifest. Verify statistics, units, dates, geographic names and source attribution.
4. Obtain approval for narration and paid generation before synthesizing new audio.
5. Run Storyrig commands rather than reimplementing their functionality.
6. Use actual audio timings to choreograph visuals and captions.
7. Preserve existing branding and renderer conventions; keep graphics legible within platform-safe areas.
8. Validate the result and present artifacts and warnings for review. Never publish automatically.

The skill must distinguish supported CLI commands from planned features and must not expose API keys or silently modify unrelated project files.

## Implementation phases

### Phase 1 — Narration MVP

- Initialize package, CLI, tests and CI.
- Implement manifest validation, configuration, voice presets and doctor command.
- Integrate ElevenLabs timestamp synthesis and cache.
- Export audio, raw/normalized alignment and build metadata.
- Provide a narration-only example and document setup.

Acceptance: a user can install Storyrig, configure a voice and generate audio with timing from another repository. Repeating the same request makes no new paid call. Mock tests cover malformed responses, missing credentials, cache misses and provider failures. An opt-in live smoke test verifies the actual SDK and audio output.

### Phase 2 — Captions and timeline

- Derive word timings, assemble scene audio and insert pauses.
- Export SRT, VTT, JSON and a renderer-neutral timeline.
- Add fixtures for punctuation, numbers, Unicode, silence and scene boundaries.

Acceptance: captions are monotonic, nonoverlapping and bounded by actual audio duration. Scene offsets account for pauses. Changing one scene regenerates only the affected audio under the scene-based strategy.

### Phase 3 — Agent integration and consumer pilots

- Ship the skill and install instructions.
- Inspect the existing `tiktoks` pipeline and integrate without replacing it.
- Produce a small sourced data-story example and a FeelLikeLA or WhatMyLA example.

Acceptance: an agent working in a separate repo can create a manifest and invoke Storyrig without copying its infrastructure. A human can reproduce the same workflow from the CLI.

### Phase 4 — Video assembly

- Add FFmpeg-based assembly of supplied images and video clips, audio mixing and caption burn-in.
- Add configurable safe-area previews, typography and branding presets.
- Validate resolution, frame rate, audio/video duration and output compatibility with FFprobe.
- Add `render`, `build` and `new` commands when implemented.

Acceptance: render a 1080 × 1920 MP4 with synchronized narration and captions; validate dimensions and duration to within one frame where practical. Test with synthetic fixtures. Review real outputs visually before release.

### Phase 5 — Optional expansion

Evaluate reusable animated chart/map components, Remotion adapters, alternate speech providers, preview UI, background music, multilingual narration and additional aspect ratios. Add only when real productions demonstrate a need. Respect licensing for fonts, music, visuals and voices.

## Field notes: LA earthquake story (Nov. 29, 2026)

First data story built end to end with Storyrig from a separate repo (`~/code/quakes`): five scenes, about 85 seconds, charts and maps drawn by the project's own Matplotlib renderer and animated to word timing. The cut that was published used a recorded human read, not synthesized narration. What that run showed, and the work it suggests:

### What worked

- The cache made going back free. After three rejected voice experiments, restoring the original manifest returned the first take byte for byte with zero billable characters.
- The per-scene dry run caught a manifest mistake. A bad edit left a stray line in one scene; the dry run showed one scene at 428 characters when 255 were expected, before any request was made.
- Word-keyed cues held up through four re-narrations and a human read. The project's renderer looks up each reveal by the spoken word and stops if the word is missing, so retimed audio needed no manual changes.
- The project-owned renderer pattern (read `timeline.json`, write one clip per scene, hand the clips to `render`) kept the charts identical between stills and video.

### Gaps to close

- **No path for recorded audio.** The author preferred their own read to the cloned voice. Using it meant leaving Storyrig: local Whisper transcription for word times, a hand-built `timeline.json`, and a direct FFmpeg mux in place of `render`. No captions exist for that cut. Add a command that takes a recording plus the manifest, aligns it locally and writes the same narration, caption and timeline outputs. It must tolerate ad-libs (the read added and changed a few words) and trim leading and trailing silence.
- **Word times are absolute in `timeline.json` but scene-relative for HTML scenes.** A renderer reading the timeline treated them as scene-relative and four of five scenes rendered with no animation, without an error. Either add scene-relative times alongside the absolute ones or say this at the top of the timeline section, with the subtraction shown.
- **No way to audition a voice change.** Trying new settings re-synthesized the whole piece each time. Add a one-scene or few-scene audition that writes to its own folder, compares settings side by side and leaves the current take alone. `context: adjacent` cannot be judged on a single scene, so an audition needs at least the scene's neighbors.
- **Takes are overwritten.** Each `narrate` replaced the previous audio and alignment, so comparing takes meant copying files by hand, and an earlier take's word timing was lost. Keep named takes, or archive the outgoing one automatically.
- **Nothing flags odd pacing.** Stability 0.3 produced mid-phrase pauses (0.28 s between "magnitude" and "5") that were only found by listening. After `narrate`, report gaps between words inside a sentence that exceed about 250 ms.
- **No timing before narration.** Animated visuals need word times, which need paid audio, so layout was checked with a project-side placeholder timeline. Offer a clearly labeled placeholder timeline for previews, and treat missing visuals as expected until narration exists instead of warning on every command.
- **Default caption position lands on the chart.** At 0.7 of frame height, burned-in captions cover visuals laid out for the platform-safe area, so captions were left off. The safe-area presets are also measured on photo posts, not video.

### Voice findings

- For the author's cloned voice, the default `documentary` preset (stability 0.5, style 0.3, no context) was preferred over every looser variant. Stability 0.3 with style 0.45 and adjacent context added pauses; stability 0.4 with numerals spelled out in `spoken_text` removed the pauses but the read was still rejected.
- A bare numeral after "magnitude" drew a hesitation; spelling it for the voice fixed that one stumble.
- With `spoken_text` set, the timeline's words carried the spoken form ("five"). Which form the caption files show was not checked; confirm and document it.

### Skill guidance to add

- For a developing story, numbers lock when the narration is paid for. Write lines that survive a data refresh ("in less than a day") or record the as-of time in `notes`, and recheck every figure before narrating.
- Suggest script edits or a short audition before changing voice settings for a whole piece, and keep the previous take so reverting is free.

## Non-goals for the MVP

No automatic story research, LLM dependency, video generation model, social publishing, cloud orchestration, database, GUI or replacement for existing graphics pipelines. No requirement to implement every proposed command before shipping narration and timing.

## Testing and release

Use mocked provider responses and small synthetic media fixtures in CI. Test manifest validation, cache invalidation, timestamp conversion, caption segmentation, failure handling and installation outside the checkout. Live synthesis tests are opt-in and require explicit credentials. Document known limitations. Pin dependencies with uv and use semantic versioning; version the manifest and output schemas independently. Choose an open-source license before public release.

## Open decisions

- Verify PyPI and CLI name availability; npm availability and sparse GitHub usage were reported by the project owner, not independently verified.
- Choose a domain only if needed. No domain is required for the MVP.
- Select and audition default voices, model and pronunciation strategy.
- Inspect existing video tooling before choosing a visual framework.
- Decide license, audio retention policy and caption design defaults.
- Confirm current ElevenLabs API behavior, pricing and usage rights before release.

## First assignment for the coding agent

Implement Phase 1 only. Start by reviewing this plan and checking the current ElevenLabs SDK documentation. Create the package, manifest schema, provider adapter, cache and CLI with tests. Use mocked responses by default. Do not make paid requests without approval. Finish with a README quickstart, a narration-only example, passing tests and a concise report of decisions, limitations and remaining work. Do not build a renderer yet.
