"""Subprocess-isolated GStreamer encoder/element preflight probing."""

from __future__ import annotations

import logging
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

logger = logging.getLogger(__name__)

_VIDEO_PROBE_CANDIDATES = (
    "vah264enc",
    "vaapih264enc",
    "nvh264enc",
    "x264enc",
    "openh264enc",
    "vp9enc",
    "vp8enc",
)
_AUDIO_PROBE_CANDIDATES = ("avenc_aac", "fdkaacenc", "faac", "opusenc")
_REQUIRED_CORE_ELEMENTS = ("pipewiresrc", "mp4mux", "matroskamux", "webmmux", "qtmux", "audiomixer")
_OPTIONAL_ELEMENTS = ("gtk4paintablesink", "ximagesrc", "glvideomixer", "pulsesrc", "level", "valve")


@dataclass
class PreflightResult:
    """Result of probing GStreamer elements on the host."""

    working_video_encoders: list[str] = field(default_factory=list)
    working_audio_encoders: list[str] = field(default_factory=list)
    available_core: dict[str, bool] = field(default_factory=dict)
    available_optional: dict[str, bool] = field(default_factory=dict)

    @property
    def can_record_mp4(self) -> bool:
        has_h264 = any(
            e in self.working_video_encoders
            for e in ("vah264enc", "vaapih264enc", "nvh264enc", "x264enc", "openh264enc")
        )
        has_aac = any(e in self.working_audio_encoders for e in ("avenc_aac", "fdkaacenc", "faac"))
        return self.available_core.get("mp4mux", False) and has_h264 and has_aac


def _probe_pipeline_subprocess(pipeline_desc: str, timeout_s: float = 5.0) -> bool:
    """Run a 2-buffer GStreamer probe in an isolated subprocess to guard against GPU driver crashes."""
    code = (
        "import sys, gi; "
        "gi.require_version('Gst', '1.0'); "
        "from gi.repository import Gst; "
        "Gst.init(None); "
        f"p = Gst.parse_launch({pipeline_desc!r}); "
        "ret = p.set_state(Gst.State.PLAYING); "
        "sys.exit(1) if ret == Gst.StateChangeReturn.FAILURE else None; "
        "bus = p.get_bus(); "
        "msg = bus.timed_pop_filtered(4 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR); "
        "p.set_state(Gst.State.NULL); "
        "sys.exit(0 if msg and msg.type == Gst.MessageType.EOS else 1)"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
        return proc.returncode == 0
    except subprocess.TimeoutExpired:
        logger.warning("Preflight probe timed out for: %s", pipeline_desc)
        return False


def probe_video_encoder(encoder: str) -> bool:
    """Test if a video encoder element exists and can actually encode 2 frames."""
    Gst.init(None)
    if Gst.ElementFactory.find(encoder) is None:
        return False
    desc = f"videotestsrc num-buffers=2 ! video/x-raw,width=320,height=240,framerate=30/1 ! videoconvert ! {encoder} ! fakesink"
    return _probe_pipeline_subprocess(desc)


def probe_audio_encoder(encoder: str) -> bool:
    """Test if an audio encoder element exists and can actually encode 2 buffers."""
    Gst.init(None)
    if Gst.ElementFactory.find(encoder) is None:
        return False
    desc = f"audiotestsrc num-buffers=2 ! audioconvert ! audioresample ! {encoder} ! fakesink"
    return _probe_pipeline_subprocess(desc)


def run_preflight() -> PreflightResult:
    """Run full environment preflight check."""
    Gst.init(None)
    result = PreflightResult()
    for el in _REQUIRED_CORE_ELEMENTS:
        result.available_core[el] = Gst.ElementFactory.find(el) is not None
    for el in _OPTIONAL_ELEMENTS:
        result.available_optional[el] = Gst.ElementFactory.find(el) is not None
    for enc in _VIDEO_PROBE_CANDIDATES:
        if probe_video_encoder(enc):
            result.working_video_encoders.append(enc)
    for enc in _AUDIO_PROBE_CANDIDATES:
        if probe_audio_encoder(enc):
            result.working_audio_encoders.append(enc)
    return result


def _detect_distro_id() -> str:
    os_release = Path("/etc/os-release")
    if not os_release.exists():
        return "linux"
    text = os_release.read_text(encoding="utf-8", errors="ignore").lower()
    if "ubuntu" in text or "debian" in text:
        return "debian"
    if "fedora" in text:
        return "fedora"
    if "arch" in text:
        return "arch"
    return "linux"


def format_doctor_report(res: Optional[PreflightResult] = None) -> str:
    """Format a human-readable diagnostic report for `linuxrec --doctor`."""
    r = res or run_preflight()
    lines = ["=== LinuxRec Doctor ==="]
    lines.append(f"Video encoders : {', '.join(r.working_video_encoders) or 'NONE'}")
    lines.append(f"Audio encoders : {', '.join(r.working_audio_encoders) or 'NONE'}")
    lines.append(
        "Core elements  : "
        + ", ".join(f"{k}={'OK' if v else 'MISSING'}" for k, v in r.available_core.items())
    )
    lines.append(
        "Optional       : "
        + ", ".join(f"{k}={'OK' if v else 'MISSING'}" for k, v in r.available_optional.items())
    )
    lines.append(f"MP4 Ready      : {'YES' if r.can_record_mp4 else 'NO'}")

    if not r.can_record_mp4:
        distro = _detect_distro_id()
        hints = {
            "debian": "sudo apt install gstreamer1.0-plugins-ugly gstreamer1.0-libav gstreamer1.0-pipewire",
            "fedora": "sudo dnf install gstreamer1-plugins-ugly-free gstreamer1-plugin-openh264 gstreamer1-libav",
            "arch": "sudo pacman -S gst-plugins-ugly gst-libav gst-plugin-pipewire",
        }
        lines.append(f"Install hint   : {hints.get(distro, 'Use Flatpak or install GStreamer H.264/AAC plugins')}")
    return "\n".join(lines)
