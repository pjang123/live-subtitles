"""Settings, stored in config.yaml next to where the app runs.

Every section except `server` can be changed while the app runs (setup page). Changes
are copied into the existing section objects, never by replacing them, because the
pipeline and the OBS client hold references to those objects.
"""

import logging
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

log = logging.getLogger(__name__)

COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class Section(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)


class AudioConfig(Section):
    device: int | None = None  # PortAudio index; None = system default
    # The mic is remembered by name too: indices shift when devices come and go.
    device_name: str | None = None
    device_hostapi: str | None = None


class SpeechConfig(Section):
    """When a sentence starts and ends (Silero speech detector)."""

    threshold: float = Field(0.5, ge=0.1, le=0.95)  # speech probability that counts as speech
    end_pause_ms: int = Field(500, ge=100, le=3000)  # this much quiet ends a sentence
    pad_ms: int = Field(200, ge=0, le=1000)  # audio kept before and after speech
    min_speech_ms: int = Field(250, ge=0, le=2000)  # shorter blips are ignored
    # Long run-on speech: after `split_after_s`, any short pause ends the sentence;
    # at `max_sentence_s` it's cut regardless.
    split_after_s: float = Field(6.0, ge=1.0, le=25.0)
    max_sentence_s: float = Field(12.0, ge=2.0, le=29.0)


class AsrConfig(Section):
    """Speech-to-text (Whisper on ONNX Runtime)."""

    size: Literal["tiny", "base", "small"] = "base"
    # "en" uses the English-only models (more accurate for English); any other
    # Whisper language code, or "auto" to detect it per sentence, uses the multilingual ones.
    language: str = "en"
    threads: int = Field(4, ge=0, le=64)  # CPU threads; 0 = all cores
    no_speech_threshold: float = Field(0.6, ge=0.0, le=1.0)
    live_words: bool = True  # show words while you're still talking
    live_every_s: float = Field(0.7, ge=0.3, le=5.0)

    @field_validator("language")
    @classmethod
    def _language(cls, value: str) -> str:
        from live_subtitles.whisper.languages import LANGUAGES

        value = value.strip().lower()
        if value != "auto" and value not in LANGUAGES:
            raise ValueError(f"unknown language '{value}'")
        return value


class CaptionsConfig(Section):
    keep_sentences: int = Field(2, ge=0, le=10)  # earlier sentences kept on screen
    hide_after_s: float = Field(4.0, ge=0.0, le=120.0)  # 0 = never hide
    new_line_per_sentence: bool = False


class StyleConfig(Section):
    """How the overlay draws the captions."""

    font: str = Field("Segoe UI", max_length=80)
    size_px: int = Field(44, ge=10, le=200)
    weight: int = Field(700, ge=100, le=900)
    color: str = "#ffffff"
    outline_color: str = "#000000"
    outline_px: float = Field(3.0, ge=0.0, le=12.0)
    shadow: bool = True
    background: str = "#000000"
    background_opacity: float = Field(0.0, ge=0.0, le=1.0)
    max_lines: int = Field(2, ge=1, le=10)
    align: Literal["left", "center", "right"] = "center"
    uppercase: bool = False
    live_opacity: float = Field(0.85, ge=0.2, le=1.0)  # words not final yet

    @field_validator("color", "outline_color", "background")
    @classmethod
    def _color(cls, value: str) -> str:
        if not COLOR.match(value):
            raise ValueError("colours are #rrggbb")
        return value.lower()

    @field_validator("font")
    @classmethod
    def _font(cls, value: str) -> str:
        # Goes into CSS: letters, digits, spaces and a few name characters only.
        if not re.fullmatch(r"[\w .\-']+", value):
            raise ValueError("font name has characters that aren't allowed")
        return value.strip()


class ObsConfig(Section):
    """OBS's built-in WebSocket server (Tools > WebSocket Server Settings)."""

    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = Field(4455, ge=1, le=65535)
    password: str = ""
    stream_captions: bool = True  # send to the stream's closed-caption track


class ServerConfig(Section):
    host: str = "127.0.0.1"
    port: int = Field(8766, ge=1, le=65535)


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    audio: AudioConfig = AudioConfig()
    speech: SpeechConfig = SpeechConfig()
    asr: AsrConfig = AsrConfig()
    captions: CaptionsConfig = CaptionsConfig()
    style: StyleConfig = StyleConfig()
    obs: ObsConfig = ObsConfig()
    server: ServerConfig = ServerConfig()


EDITABLE = ("audio", "speech", "asr", "captions", "style", "obs")


def load_config(path: Path) -> AppConfig:
    if not path.exists():
        return AppConfig()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        return AppConfig.model_validate(data)
    except ValueError:
        # A hand-edited value that's out of range shouldn't stop the app: keep the
        # sections that are valid, use defaults for the others.
        log.warning("Some settings in %s are invalid; using defaults for those", path)
        config = AppConfig()
        for name in AppConfig.model_fields:
            try:
                section = type(getattr(config, name)).model_validate(data.get(name) or {})
                setattr(config, name, section)
            except ValueError as exc:
                log.warning("  %s: %s", name, exc)
        return config


def save_config(config: AppConfig, path: Path) -> None:
    text = yaml.safe_dump(config.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def apply_patch(config: AppConfig, patch: dict[str, Any]) -> set[str]:
    """Validate `patch` ({section: {field: value}}) as a whole, then copy it into
    `config`'s existing section objects. Returns the "section.field" names that
    changed. Raises ValueError (nothing changed) if anything is invalid."""
    validated: dict[str, BaseModel] = {}
    for name, values in patch.items():
        if name not in EDITABLE or not isinstance(values, dict):
            raise ValueError(f"'{name}' can't be changed here")
        section = getattr(config, name)
        unknown = set(values) - set(type(section).model_fields)
        if unknown:
            raise ValueError(f"unknown setting {name}.{sorted(unknown)[0]}")
        validated[name] = type(section).model_validate({**section.model_dump(), **values})
    changed = set()
    for name, new in validated.items():
        section = getattr(config, name)
        for field in type(section).model_fields:
            value = getattr(new, field)
            if getattr(section, field) != value:
                setattr(section, field, value)
                changed.add(f"{name}.{field}")
    return changed
