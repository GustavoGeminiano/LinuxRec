"""Application-wide constants for LinuxRec."""

from pathlib import Path

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib

APP_ID = "io.github.linuxrec.LinuxRec"
APP_NAME = "LinuxRec"
VERSION = "0.1.0"

CONFIG_DIR = Path.home() / ".config" / "linuxrec"
CONFIG_FILE = CONFIG_DIR / "config.json"
CACHE_DIR = Path.home() / ".cache" / "linuxrec"

_XDG_VIDEOS = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_VIDEOS)
DEFAULT_OUTPUT_DIR = (Path(_XDG_VIDEOS) if _XDG_VIDEOS else (Path.home() / "Videos")) / "LinuxRec"

VALID_OUTPUT_FORMATS = ("mp4", "mkv", "webm", "mov")
VALID_CAPTURE_MODES = ("monitor", "window", "region")
VALID_QUALITIES = ("high", "medium", "compact")
VALID_HW_ACCEL = ("auto", "cpu")
VALID_PIP_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")
VALID_PIP_SIZES = ("small", "medium", "large")
VALID_PIP_SHAPES = ("round", "square")
