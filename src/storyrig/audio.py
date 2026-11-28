"""Media inspection with FFprobe."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import wave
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


def format_sample_rate(output_format: str) -> int:
    """Sample rate named in a provider format such as ``mp3_44100_128``."""
    parts = output_format.split("_")
    try:
        return int(parts[1])
    except (IndexError, ValueError) as exc:
        raise AudioToolError(f"Cannot read sample rate from '{output_format}'.") from exc


def _ffmpeg() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise AudioToolError(
            "ffmpeg was not found. Install FFmpeg (for example `brew install ffmpeg`) "
            "and run `storyrig doctor`."
        )
    return ffmpeg


def decode_pcm(path: Path, output_format: str) -> bytes:
    """Decode provider audio to mono 16-bit little-endian PCM at its native rate.

    This is the single lossless intermediate used for assembly, so provider
    audio is decoded once and never re-encoded scene by scene.
    """
    codec = output_format.split("_", 1)[0]
    rate = format_sample_rate(output_format)
    if codec == "pcm":
        data = path.read_bytes()
        return data[: len(data) - len(data) % 2]
    raw_input = {"ulaw": "mulaw", "alaw": "alaw"}.get(codec)
    command = [_ffmpeg(), "-v", "error", "-nostdin"]
    if raw_input:
        command += ["-f", raw_input, "-ar", str(rate), "-ac", "1"]
    command += ["-i", str(path), "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1"]
    command += ["-ar", str(rate), "-"]
    try:
        out = subprocess.run(command, capture_output=True, timeout=300, check=True)
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip()
        raise AudioToolError(f"ffmpeg could not decode {path}: {detail}") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise AudioToolError(f"ffmpeg could not decode {path}: {exc}") from exc
    if len(out.stdout) < 2:
        raise AudioToolError(f"{path} contains no decodable audio.")
    return out.stdout[: len(out.stdout) - len(out.stdout) % 2]


def wav_bytes(pcm: bytes, sample_rate: int) -> bytes:
    """Wrap mono 16-bit PCM in a WAV container."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


def encode_mp3(wav_path: Path, bitrate: str = "192k") -> bytes:
    """Encode a WAV file to MP3 once, returning the encoded bytes."""
    command = [_ffmpeg(), "-v", "error", "-nostdin", "-i", str(wav_path)]
    # Metadata is dropped, but the encoder-delay header is kept so players
    # trim MP3 priming samples and stay in sync with the timeline.
    command += ["-map_metadata", "-1"]
    command += ["-c:a", "libmp3lame", "-b:a", bitrate, "-f", "mp3", "-"]
    try:
        out = subprocess.run(command, capture_output=True, timeout=600, check=True)
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip()
        raise AudioToolError(f"ffmpeg could not encode {wav_path}: {detail}") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise AudioToolError(f"ffmpeg could not encode {wav_path}: {exc}") from exc
    return out.stdout
