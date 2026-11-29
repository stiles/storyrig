"""User and project configuration, credentials and voice presets.

Precedence, lowest to highest: built-in presets, user config, project
config (``storyrig.yaml`` beside the manifest), then the manifest itself.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

import platformdirs
import yaml
from dotenv import dotenv_values

APP_NAME = "storyrig"
PROJECT_CONFIG_NAME = "storyrig.yaml"
API_KEY_ENV = {"elevenlabs": "ELEVENLABS_API_KEY"}


class ConfigError(Exception):
    """Configuration is unreadable or incomplete."""


def user_config_dir() -> Path:
    override = os.environ.get("STORYRIG_CONFIG_DIR")
    return Path(override).expanduser() if override else Path(platformdirs.user_config_dir(APP_NAME))


def default_cache_dir() -> Path:
    return Path(platformdirs.user_cache_dir(APP_NAME))


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Cannot read config {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Config {path} must be a YAML mapping.")
    return data


def _builtin_presets() -> dict[str, Any]:
    presets = resources.files("storyrig").joinpath("presets")
    merged: dict[str, Any] = {}
    for name in ("voices.yaml", "captions.yaml", "safe_areas.yaml"):
        merged.update(yaml.safe_load(presets.joinpath(name).read_text(encoding="utf-8")) or {})
    return merged


@dataclass
class Config:
    defaults: dict[str, Any] = field(default_factory=dict)
    voices: dict[str, dict[str, Any]] = field(default_factory=dict)
    captions: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Parts of the frame each platform's own interface covers, for `preview`.
    safe_areas: dict[str, dict[str, Any]] = field(default_factory=dict)
    cache_dir: Path = field(default_factory=default_cache_dir)
    # Directories searched for a .env file, in order.
    dotenv_dirs: list[Path] = field(default_factory=list)

    def api_key(self, provider: str) -> str | None:
        """Find the provider API key. The value is never logged or stored."""
        name = API_KEY_ENV.get(provider)
        if name is None:
            return None
        if os.environ.get(name):
            return os.environ[name]
        for directory in self.dotenv_dirs:
            value = dotenv_values(directory / ".env").get(name)
            if value:
                return value
        return None


def load_config(project_dir: Path | None = None) -> Config:
    """Merge built-in presets, user config and optional project config."""
    config_dir = user_config_dir()
    layers = [_builtin_presets(), _read_yaml(config_dir / "config.yaml")]
    dotenv_dirs = []
    if project_dir is not None:
        layers.append(_read_yaml(project_dir / PROJECT_CONFIG_NAME))
        dotenv_dirs.append(project_dir)
    dotenv_dirs.append(config_dir)

    defaults: dict[str, Any] = {}
    voices: dict[str, dict[str, Any]] = {}
    captions: dict[str, dict[str, Any]] = {}
    safe_areas: dict[str, dict[str, Any]] = {}
    cache_dir: Path | None = None
    for layer in layers:
        defaults.update(layer.get("defaults") or {})
        for kind, target in (
            ("voices", voices),
            ("captions", captions),
            ("safe_areas", safe_areas),
        ):
            for alias, preset in (layer.get(kind) or {}).items():
                if not isinstance(preset, dict):
                    raise ConfigError(f"Preset '{alias}' under `{kind}` must be a mapping.")
                target[alias] = {**target.get(alias, {}), **preset}
        if layer.get("cache_dir"):
            cache_dir = Path(str(layer["cache_dir"])).expanduser()

    env_cache = os.environ.get("STORYRIG_CACHE_DIR")
    if env_cache:
        cache_dir = Path(env_cache).expanduser()
    return Config(
        defaults=defaults,
        voices=voices,
        captions=captions,
        safe_areas=safe_areas,
        cache_dir=cache_dir or default_cache_dir(),
        dotenv_dirs=dotenv_dirs,
    )
