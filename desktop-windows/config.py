"""Configuration, speed presets, shared protocol loader, and .env management for AeroMind Windows."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
REPO_ROOT = BASE_DIR.parent
SHARED_DIR = REPO_ROOT / "shared"


@dataclass(frozen=True)
class SpeedPreset:
    """Velocity and timing parameters for human-like cursor and typing motion."""

    name: str
    min_duration_sec: float
    max_duration_sec: float
    min_steps: int
    max_steps: int
    arc_ratio: float
    char_delay_sec: float
    paste_threshold: int = 40


SPEED_PRESETS: dict[str, SpeedPreset] = {
    "slow": SpeedPreset(
        name="slow",
        min_duration_sec=0.38,
        max_duration_sec=0.68,
        min_steps=26,
        max_steps=46,
        arc_ratio=0.14,
        char_delay_sec=0.024,
    ),
    "balanced": SpeedPreset(
        name="balanced",
        min_duration_sec=0.14,
        max_duration_sec=0.28,
        min_steps=12,
        max_steps=24,
        arc_ratio=0.10,
        char_delay_sec=0.008,
    ),
    "fast": SpeedPreset(
        name="fast",
        min_duration_sec=0.05,
        max_duration_sec=0.12,
        min_steps=7,
        max_steps=13,
        arc_ratio=0.06,
        char_delay_sec=0.002,
    ),
}


def load_shared_protocol(shared_dir: Path = SHARED_DIR) -> dict[str, Any]:
    """Load the single-source-of-truth Gemini Live protocol and tool schemas."""
    protocol_path = shared_dir / "protocol.json"
    with protocol_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_tone_palette(shared_dir: Path = SHARED_DIR) -> dict[str, Any]:
    """Load shared UI color and cursor-speed mappings per vocal tone."""
    palette_path = shared_dir / "tone_palette.json"
    with palette_path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_system_prompt(shared_dir: Path = SHARED_DIR) -> str:
    """Load the shared multilingual, tone-aware system persona prompt."""
    prompt_path = shared_dir / "system_prompt.md"
    return prompt_path.read_text(encoding="utf-8").strip()


@dataclass
class AeroConfig:
    """Runtime configuration resolved from .env, shared/protocol.json, and CLI flags."""

    api_key: str = ""
    model: str = "gemini-4-live"
    api_version: str = "v1beta"
    voice_name: str = "Kore"
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000
    audio_channels: int = 1
    audio_chunk_ms: int = 100
    max_frame_width: int = 1920
    jpeg_quality: int = 82
    capture_fps: float = 1.5
    speed_preset: str = "fast"
    dry_run: bool = False
    no_audio: bool = False
    require_open_close_permission: bool = False
    enable_web_search: bool = False
    double_esc_window_sec: float = 0.8
    mouse_override_px: float = 40.0
    toggle_hotkey: str = "<ctrl>+<shift>+<space>"
    protocol: dict[str, Any] = field(default_factory=dict)
    tone_palette: dict[str, Any] = field(default_factory=dict)
    system_prompt: str = ""

    @classmethod
    def load(
        cls,
        *,
        dry_run: bool = False,
        no_audio: bool = False,
        speed: str | None = None,
        env_path: Path | None = None,
    ) -> "AeroConfig":
        """Load configuration from environment variables and shared JSON/Markdown files."""
        # Prefer desktop-windows/.env, then fallback to repo root .env.
        if env_path is not None and env_path.exists():
            load_dotenv(env_path, override=False)
        else:
            local_env = BASE_DIR / ".env"
            root_env = REPO_ROOT / ".env"
            if local_env.exists():
                load_dotenv(local_env, override=False)
            elif root_env.exists():
                load_dotenv(root_env, override=False)

        protocol = load_shared_protocol()
        tone_palette = load_tone_palette()
        system_prompt = load_system_prompt()
        live_cfg = protocol.get("live_api", {})
        audio_in = live_cfg.get("audio_input", {})
        audio_out = live_cfg.get("audio_output", {})
        video_in = live_cfg.get("video_input", {})

        resolved_speed = (speed or os.getenv("AEROMIND_SPEED") or "fast").strip().lower()
        if resolved_speed not in SPEED_PRESETS:
            resolved_speed = "fast"

        fps_env = os.getenv("AEROMIND_FPS")
        max_w_env = os.getenv("AEROMIND_MAX_WIDTH")
        qual_env = os.getenv("AEROMIND_JPEG_QUALITY")

        return cls(
            api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            model=os.getenv("AEROMIND_MODEL", live_cfg.get("model", "gemini-4-live")).strip(),
            api_version=live_cfg.get("api_version", "v1beta"),
            voice_name=os.getenv("AEROMIND_VOICE", live_cfg.get("voice_name", "Kore")).strip(),
            input_sample_rate=int(audio_in.get("sample_rate_hz", 16000)),
            output_sample_rate=int(audio_out.get("sample_rate_hz", 24000)),
            audio_channels=int(audio_in.get("channels", 1)),
            audio_chunk_ms=int(audio_in.get("chunk_ms", 100)),
            max_frame_width=int(max_w_env) if max_w_env else max(1920, int(video_in.get("max_width_px", 1280))),
            jpeg_quality=int(qual_env) if qual_env else max(82, int(video_in.get("jpeg_quality", 70))),
            capture_fps=float(fps_env) if fps_env else max(1.5, float(video_in.get("fps", 1.0))),
            speed_preset=resolved_speed,
            require_open_close_permission=os.getenv("AEROMIND_ASK_OPEN_CLOSE", "0").strip() in ("1", "true", "True"),
            enable_web_search=os.getenv("AEROMIND_WEB_SEARCH", "0").strip() in ("1", "true", "True"),
            dry_run=dry_run,
            no_audio=no_audio,
            protocol=protocol,
            tone_palette=tone_palette,
            system_prompt=system_prompt,
        )

    def get_speed_preset(self, override: str | None = None) -> SpeedPreset:
        """Return the active SpeedPreset, defaulting to balanced on unknown keys."""
        key = (override or self.speed_preset).lower()
        return SPEED_PRESETS.get(key, SPEED_PRESETS["balanced"])
