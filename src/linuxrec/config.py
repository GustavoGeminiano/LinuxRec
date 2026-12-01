"""Configuration management with JSON persistence and validation."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from linuxrec.constants import (
    CONFIG_FILE,
    DEFAULT_OUTPUT_DIR,
    VALID_CAPTURE_MODES,
    VALID_HW_ACCEL,
    VALID_OUTPUT_FORMATS,
    VALID_PIP_CORNERS,
    VALID_PIP_SHAPES,
    VALID_PIP_SIZES,
    VALID_QUALITIES,
)

logger = logging.getLogger(__name__)


def _validated(value: Any, allowed: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


@dataclass
class RegionRect:
    """Logical screen region selected by the user."""

    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0

    @property
    def is_valid(self) -> bool:
        return self.width > 16 and self.height > 16


@dataclass
class AppConfig:
    """Persistent user configuration for LinuxRec."""

    # Capture
    capture_mode: str = "monitor"
    show_cursor: bool = True
    countdown_seconds: int = 3
    portal_restore_token: str = ""
    last_region: dict[str, int] = field(default_factory=dict)

    # Video & Output Format
    output_format: str = "mp4"
    fps: int = 60
    quality: str = "high"
    hardware_accel: str = "auto"
    output_dir: str = str(DEFAULT_OUTPUT_DIR)
    open_preview_on_stop: bool = False

    # Audio
    record_system_audio: bool = True
    system_audio_device: str = "@DEFAULT_MONITOR@"
    record_mic: bool = True
    mic_device: str = "default"

    # Webcam PiP
    webcam_enabled: bool = False
    webcam_device: str = "auto"
    webcam_corner: str = "bottom-right"
    webcam_size: str = "medium"
    webcam_shape: str = "round"
    webcam_mirror: bool = True

    def validate(self) -> None:
        """Clamp and sanitize all fields to safe defaults."""
        self.capture_mode = _validated(self.capture_mode, VALID_CAPTURE_MODES, "monitor")
        self.output_format = _validated(self.output_format, VALID_OUTPUT_FORMATS, "mp4")
        self.quality = _validated(self.quality, VALID_QUALITIES, "high")
        self.hardware_accel = _validated(self.hardware_accel, VALID_HW_ACCEL, "auto")
        self.webcam_corner = _validated(self.webcam_corner, VALID_PIP_CORNERS, "bottom-right")
        self.webcam_size = _validated(self.webcam_size, VALID_PIP_SIZES, "medium")
        self.webcam_shape = _validated(self.webcam_shape, VALID_PIP_SHAPES, "round")

        if self.fps not in (30, 60):
            self.fps = 60
        if self.countdown_seconds not in (0, 3, 5):
            self.countdown_seconds = 3
        if not isinstance(self.output_dir, str) or not self.output_dir.strip():
            self.output_dir = str(DEFAULT_OUTPUT_DIR)

    @classmethod
    def load(cls, path: Path = CONFIG_FILE) -> "AppConfig":
        """Load configuration from JSON file, falling back to defaults."""
        if not path.exists():
            cfg = cls()
            cfg.validate()
            return cfg
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Config JSON root must be an object")
            known_fields = {f for f in cls.__dataclass_fields__}
            filtered = {k: v for k, v in raw.items() if k in known_fields}
            cfg = cls(**filtered)
            cfg.validate()
            return cfg
        except Exception as exc:
            logger.warning("Failed to load config from %s (%s); using defaults.", path, exc)
            cfg = cls()
            cfg.validate()
            return cfg

    def save(self, path: Path = CONFIG_FILE) -> None:
        """Persist configuration atomically to disk."""
        self.validate()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(path)
