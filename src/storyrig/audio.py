"""Media inspection with FFprobe."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


class AudioToolError(Exception):
    """FFprobe is unavailable or could not read a file."""


# Headerless formats FFprobe cannot identify: bytes per second of mono audio.
_RAW_BYTES_PER_SAMPLE = {"pcm": 2, "ulaw": 1, "alaw": 1}


def tool_version(name: str) -> str | None:
    """First line of `<name> -version`, or None if the tool is not installed."""
    executable = shutil.which(name)
    if executable is None:
        return None
    try:
        out = subprocess.run(
            [executable, "-version"], capture_output=True, text=True, timeout=10, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.splitlines()[0] if out.stdout else name


def duration_ms(path: Path, output_format: str | None = None) -> int:
    """Actual duration of an audio file in integer milliseconds.

    Uses the decoded container duration from FFprobe. Raw formats (``pcm_*``,
    ``ulaw_*``, ``alaw_*``) have no header, so their duration is computed from
    the byte length and the sample rate in the format name.
    """
    if output_format:
        codec, _, rest = output_format.partition("_")
        if codec in _RAW_BYTES_PER_SAMPLE:
            try:
                sample_rate = int(rest.split("_")[0])
            except ValueError as exc:
                raise AudioToolError(f"Cannot read sample rate from '{output_format}'.") from exc
            samples = path.stat().st_size / _RAW_BYTES_PER_SAMPLE[codec]
            return round(samples * 1000 / sample_rate)

    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise AudioToolError(
            "ffprobe was not found. Install FFmpeg (for example `brew install ffmpeg`) "
            "and run `storyrig doctor`."
        )
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        seconds = float(json.loads(out.stdout)["format"]["duration"])
    except subprocess.CalledProcessError as exc:
        raise AudioToolError(f"ffprobe could not read {path}: {exc.stderr.strip()}") from exc
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise AudioToolError(f"ffprobe could not measure {path}: {exc}") from exc
    if seconds <= 0:
        raise AudioToolError(f"{path} has no audio duration.")
    return round(seconds * 1000)
