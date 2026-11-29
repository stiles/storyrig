# Agent notes for Storyrig

Read [PLANNING.md](PLANNING.md) first. It is the source of truth for scope and phases. Phases 1 to 4 (narration, captions, timeline, agent skill, video assembly) are implemented, except Phase 4's branding presets, which were dropped: brand lives in each project. From Phase 5, capture of animated HTML scenes is implemented because a real production needed it; do not build the rest of Phase 5 unless asked.

## Rules

- Never make a paid provider request without explicit approval. Tests use mocks. The live test in `tests/test_live.py` is opt-in.
- Never put API keys in manifests, logs, cache keys, reports or committed files.
- Never invent timestamps. Reject malformed provider alignment instead of patching it.
- Do not retry a request that may have been billed.
- Never replace an approved take without `--replace-approved`, and never revoke an approval unless asked.
- Keep the CLI and the Python API on the same functions. Every command must work without an LLM.
- Create modules only when their functionality is implemented.
- Captured scenes are a pure function of time. Never capture by playing a page in real time.
- Never stretch, speed up or slow down a visual. Report every pad, crop, hold or cut as a warning.
- Keep time in integer milliseconds. Derive offsets and frames from absolute positions, never by summing rounded durations.

## Commands

```bash
uv sync
uv run pytest                  # capture tests need Chrome, or `uv run playwright install chromium`
uv run ruff check . && uv run ruff format .
uv run storyrig doctor
```

## Layout

- `src/storyrig/manifest.py`: manifest schema and validation
- `src/storyrig/config.py`: config layers, credentials, voice presets
- `src/storyrig/providers/`: provider interface and the ElevenLabs adapter
- `src/storyrig/alignment.py`: alignment validation and word timing
- `src/storyrig/build.py`: `build` (all stages in order) and `new` (scaffold from `templates/`)
- `src/storyrig/cache.py`: content-addressed audio cache
- `src/storyrig/narration.py`: planning, synthesis, audio assembly and output files
- `src/storyrig/approval.py`: approval lock on takes a human has accepted
- `src/storyrig/audio.py`: FFmpeg and FFprobe helpers
- `src/storyrig/capture.py`: frame-by-frame capture of HTML scenes with a headless browser (optional `capture` extra)
- `src/storyrig/captions.py`: caption segmentation, SRT, WebVTT and JSON
- `src/storyrig/overlay.py`: caption images for burn-in, drawn with Pillow
- `src/storyrig/preview.py`: frames of the rendered video under a platform's interface
- `src/storyrig/render.py`: FFmpeg video assembly and FFprobe checks
- `src/storyrig/timeline.py`: renderer-neutral timeline and frame conversion
- `src/storyrig/cli.py`: Typer CLI
- `src/storyrig/presets/`, `src/storyrig/templates/`: built-in presets and manifest templates, packaged with the wheel
- `skills/storyrig/`: the agent skill for consuming projects. Update it when commands, manifest fields or the timeline format change.

Anything that changes synthesized audio must be part of `SynthesisRequest.cache_payload()`. Bump `CACHE_SCHEMA_VERSION` if the meaning of a cache entry changes.
