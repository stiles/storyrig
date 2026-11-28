"""Captions from word timing: phrase segmentation, SRT, WebVTT and JSON.

Cues never span a scene boundary, never overlap, and never extend past the
audio of the scene they belong to.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from storyrig.alignment import Word, words_from_alignment
from storyrig.config import Config
from storyrig.manifest import Manifest
from storyrig.narration import (
    NarrationError,
    _json_bytes,
    _write_atomic,
    load_narration,
    record_stage,
)

CAPTIONS_SCHEMA_VERSION = 1
DEFAULT_PRESET = "editorial"

_SENTENCE_END = (".", "!", "?", "…")
_CLAUSE_END = (",", ";", ":", "—", "–")
_CLOSERS = "\"'”’)]»"
_ABBREVIATIONS = {
    *("mr.", "mrs.", "ms.", "dr.", "st.", "vs.", "jr.", "sr.", "no.", "mt.", "ft."),
    # AP-style month abbreviations, as in "Sept. 9".
    *("jan.", "feb.", "aug.", "sept.", "sep.", "oct.", "nov.", "dec."),
}


@dataclass(frozen=True)
class CaptionStyle:
    max_line_chars: int = 32
    max_lines: int = 2

    def to_dict(self) -> dict[str, int]:
        return {"max_line_chars": self.max_line_chars, "max_lines": self.max_lines}


@dataclass(frozen=True)
class Cue:
    index: int
    scene: str
    start_ms: int
    end_ms: int
    lines: tuple[str, ...]
    words: tuple[Word, ...]

    @property
    def text(self) -> str:
        return " ".join(self.lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "scene": self.scene,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "text": self.text,
            "lines": list(self.lines),
            "words": [w.to_dict() for w in self.words],
        }


def resolve_style(manifest: Manifest, config: Config) -> CaptionStyle:
    """Preset from config, then explicit overrides from the manifest."""
    name = manifest.captions.preset or DEFAULT_PRESET
    if name not in config.captions:
        known = ", ".join(sorted(config.captions)) or "none defined"
        raise NarrationError(f"Unknown caption preset '{name}'. Known presets: {known}.")
    values = {
        k: v for k, v in config.captions[name].items() if k in ("max_line_chars", "max_lines")
    }
    for key in ("max_line_chars", "max_lines"):
        override = getattr(manifest.captions, key)
        if override is not None:
            values[key] = override
    try:
        style = CaptionStyle(**{k: int(v) for k, v in values.items()})
    except (TypeError, ValueError) as exc:
        raise NarrationError(f"Caption preset '{name}' has invalid values.") from exc
    if style.max_line_chars < 1 or style.max_lines < 1:
        raise NarrationError(f"Caption preset '{name}' needs positive line limits.")
    return style


def _key(token: str) -> str:
    return "".join(ch for ch in token.casefold() if ch.isalnum())


def map_display_text(words: list[Word], display_text: str) -> tuple[list[Word], bool]:
    """Give display text the timing of the spoken words it replaces.

    Words that match keep their own timing. Where the written form differs
    ("Feel Like LA dot com" shown as "FeelLikeLA.com"), the replacement becomes
    one unit spanning the spoken words it stands for, so no boundary is
    invented. Returns the units and whether every word mapped one to one.
    """
    tokens = display_text.split()
    matcher = difflib.SequenceMatcher(
        a=[_key(w.text) for w in words], b=[_key(t) for t in tokens], autojunk=False
    )
    units: list[Word] = []
    exact = True
    prefix: list[str] = []  # display-only tokens waiting for a timed unit

    def add(text: str, start_ms: int, end_ms: int) -> None:
        units.append(Word(" ".join([*prefix, text]), start_ms, end_ms))
        prefix.clear()

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for word, token in zip(words[i1:i2], tokens[j1:j2], strict=True):
                add(token, word.start_ms, word.end_ms)
        elif tag == "replace":
            exact = False
            add(" ".join(tokens[j1:j2]), words[i1].start_ms, words[i2 - 1].end_ms)
        elif tag == "insert":
            exact = False
            extra = " ".join(tokens[j1:j2])
            if units:
                last = units.pop()
                units.append(Word(f"{last.text} {extra}", last.start_ms, last.end_ms))
            else:
                prefix.append(extra)
        else:  # delete: spoken but not shown
            exact = False
    if prefix and words:
        units.append(Word(" ".join(prefix), words[0].start_ms, words[-1].end_ms))
    return units, exact


def _greedy_lines(tokens: list[str], width: int) -> list[str]:
    lines: list[str] = []
    for token in tokens:
        if lines and len(lines[-1]) + 1 + len(token) <= width:
            lines[-1] += " " + token
        else:
            lines.append(token)
    return lines


def wrap(text: str, style: CaptionStyle) -> list[str]:
    """Wrap cue text into lines, balancing two-line cues."""
    tokens = text.split()
    lines = _greedy_lines(tokens, style.max_line_chars)
    if len(lines) != 2:
        return lines
    best = lines
    for split in range(1, len(tokens)):
        top, bottom = " ".join(tokens[:split]), " ".join(tokens[split:])
        if max(len(top), len(bottom)) > style.max_line_chars:
            continue
        if abs(len(top) - len(bottom)) < abs(len(best[0]) - len(best[1])):
            best = [top, bottom]
    return best


def _fits(units: list[Word], style: CaptionStyle) -> bool:
    lines = _greedy_lines(" ".join(u.text for u in units).split(), style.max_line_chars)
    return len(lines) <= style.max_lines and all(len(x) <= style.max_line_chars for x in lines)


def _ends_sentence(text: str, following: Word | None) -> bool:
    core = text.rstrip(_CLOSERS)
    if not core.endswith(_SENTENCE_END):
        return False
    if core.endswith((".",)) and not core.endswith("..."):
        if core.casefold() in _ABBREVIATIONS:
            return False
        # "L.A. today": a full stop followed by a lowercase word is not a sentence end.
        if following is not None and following.text[:1].islower():
            return False
    return True


def _length(units: list[Word]) -> int:
    return len(" ".join(u.text for u in units))


def _split_balanced(units: list[Word], style: CaptionStyle) -> list[list[Word]]:
    """Split a sentence that is too long for one cue into even parts.

    Halving (rather than filling each cue to the brim) avoids leaving a
    single orphaned word in the last cue. A break after a comma or other
    clause mark is preferred over a slightly more even break mid-phrase.
    """
    if len(units) < 2 or _fits(units, style):
        return [units]
    clause_bonus = style.max_line_chars * style.max_lines * 3 // 4
    best_split, best_cost = 1, None
    for split in range(1, len(units)):
        cost = abs(_length(units[:split]) - _length(units[split:]))
        if units[split - 1].text.rstrip(_CLOSERS).endswith(_CLAUSE_END):
            cost -= clause_bonus
        if best_cost is None or cost < best_cost:
            best_split, best_cost = split, cost
    return [
        *_split_balanced(units[:best_split], style),
        *_split_balanced(units[best_split:], style),
    ]


def segment(units: list[Word], style: CaptionStyle) -> list[list[Word]]:
    """Group timed units into cues: one sentence per cue, split evenly if long."""
    groups: list[list[Word]] = []
    sentence: list[Word] = []
    for i, unit in enumerate(units):
        sentence.append(unit)
        following = units[i + 1] if i + 1 < len(units) else None
        if _ends_sentence(unit.text, following):
            groups.extend(_split_balanced(sentence, style))
            sentence = []
    if sentence:
        groups.extend(_split_balanced(sentence, style))
    return groups


def build_cues(
    document: dict[str, Any], alignments: dict[str, Any], style: CaptionStyle
) -> tuple[list[Cue], list[str]]:
    """Build cues for every narrated scene, in absolute milliseconds."""
    cues: list[Cue] = []
    warnings: list[str] = []
    for scene in document["scenes"]:
        if scene["kind"] != "narrated":
            continue
        scene_id, offset, scene_end = scene["id"], scene["start_ms"], scene["end_ms"]
        words = words_from_alignment(alignments[scene_id])
        # Captions show the written form: display_text if given, otherwise the
        # narration whenever spoken_text respells it for pronunciation.
        written = scene.get("display_text")
        if not written and scene.get("spoken_text") != scene.get("text"):
            written = scene.get("text")
        if written:
            units, exact = map_display_text(words, written)
            if not exact:
                warnings.append(
                    f"scene '{scene_id}': the caption text does not match the spoken words one "
                    "to one; differing phrases are timed as single units. Review these captions."
                )
        else:
            units = words

        for group in segment(units, style):
            placed = []
            for unit in group:
                end = min(offset + unit.end_ms, scene_end)
                placed.append(Word(unit.text, min(offset + unit.start_ms, end), end))
            start, end = placed[0].start_ms, placed[-1].end_ms
            if cues and start < cues[-1].end_ms:
                start = cues[-1].end_ms
            if end <= start:
                warnings.append(
                    f"scene '{scene_id}': dropped caption with no duration: "
                    f'"{" ".join(u.text for u in placed)}"'
                )
                continue
            lines = wrap(" ".join(u.text for u in placed), style)
            if len(lines) > style.max_lines or any(len(x) > style.max_line_chars for x in lines):
                warnings.append(f"scene '{scene_id}': caption exceeds the line limits: {lines}")
            cues.append(Cue(len(cues) + 1, scene_id, start, end, tuple(lines), tuple(placed)))
    return cues, warnings


def _timestamp(ms: int, separator: str) -> str:
    hours, rest = divmod(ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{millis:03d}"


def to_srt(cues: list[Cue]) -> str:
    blocks = [
        f"{cue.index}\n{_timestamp(cue.start_ms, ',')} --> {_timestamp(cue.end_ms, ',')}\n"
        + "\n".join(cue.lines)
        + "\n"
        for cue in cues
    ]
    return "\n".join(blocks)


def _vtt_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def to_vtt(cues: list[Cue]) -> str:
    blocks = ["WEBVTT\n"]
    for cue in cues:
        blocks.append(
            f"{cue.index}\n{_timestamp(cue.start_ms, '.')} --> {_timestamp(cue.end_ms, '.')}\n"
            + "\n".join(_vtt_escape(line) for line in cue.lines)
            + "\n"
        )
    return "\n".join(blocks)


def write_captions(
    manifest_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Write captions.srt, captions.vtt and captions.json from built narration.

    Returns a summary with the cue count, files and warnings. Requires
    ``narrate`` to have been run for the current manifest.
    """
    outputs = load_narration(manifest_path, output_dir=output_dir, config=config)
    if not outputs.manifest.captions.enabled:
        return {"enabled": False, "cues": 0, "files": {}, "warnings": [], "output_dir": ""}
    style = resolve_style(outputs.manifest, outputs.config)
    cues, warnings = build_cues(outputs.document, outputs.alignments, style)
    out = outputs.output_dir
    document = {
        "schema_version": CAPTIONS_SCHEMA_VERSION,
        "id": outputs.document["id"],
        "style": style.to_dict(),
        "duration_ms": outputs.document["total_duration_ms"],
        "cues": [cue.to_dict() for cue in cues],
    }
    files = {
        "captions.srt": _write_atomic(out / "captions.srt", to_srt(cues).encode("utf-8")),
        "captions.vtt": _write_atomic(out / "captions.vtt", to_vtt(cues).encode("utf-8")),
        "captions.json": _write_atomic(out / "captions.json", _json_bytes(document)),
    }
    record_stage(out, "captions", files, warnings)
    return {
        "enabled": True,
        "cues": len(cues),
        "files": files,
        "warnings": warnings,
        "output_dir": str(out),
    }
