"""Audio VU meter and feedback-protected 'Hear myself' loopback monitor."""

from __future__ import annotations

import logging
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GLib", "2.0")
from gi.repository import GLib, Gst

logger = logging.getLogger(__name__)

FEEDBACK_THRESHOLD_DB = -6.0
FEEDBACK_SUSTAIN_S = 0.5
LOOPBACK_AUTO_STOP_S = 60


class FeedbackDetector:
    """Detects sustained high RMS levels (> -6 dBFS for > 500ms) indicating Larsen feedback."""

    def __init__(self, threshold_db: float = FEEDBACK_THRESHOLD_DB, sustain_s: float = FEEDBACK_SUSTAIN_S) -> None:
        self.threshold_db = threshold_db
        self.sustain_s = sustain_s
        self._high_since: Optional[float] = None

    def feed(self, rms_db: float, now: Optional[float] = None) -> bool:
        """Return True if sustained feedback is detected."""
        ts = now if now is not None else time.monotonic()
        if rms_db > self.threshold_db:
            if self._high_since is None:
                self._high_since = ts
            elif ts - self._high_since >= self.sustain_s:
                return True
        else:
            self._high_since = None
        return False

    def reset(self) -> None:
        self._high_since = None


class AudioMonitor:
    """Manages on-demand microphone VU meter and safe loopback ('Hear myself')."""

    def __init__(
        self,
        *,
        on_level: Optional[Callable[[float], None]] = None,
        on_feedback: Optional[Callable[[], None]] = None,
        on_loopback_stopped: Optional[Callable[[], None]] = None,
    ) -> None:
        Gst.init(None)
        self._on_level = on_level
        self._on_feedback = on_feedback
        self._on_loopback_stopped = on_loopback_stopped

        self._pipeline: Optional[Gst.Pipeline] = None
        self._bus_watch_id: int = 0
        self._auto_stop_id: Optional[int] = None
        self._loopback_active = False
        self._feedback = FeedbackDetector()

    @property
    def loopback_active(self) -> bool:
        return self._loopback_active

    def start(
        self,
        *,
        mic_device: str = "default",
        loopback: bool = False,
        use_test_source: bool = False,
    ) -> None:
        """Start VU metering (and optional low-latency headphone loopback)."""
        self.stop()
        self._feedback.reset()
        self._loopback_active = loopback

        src_desc = (
            "audiotestsrc is-live=true wave=sine freq=440"
            if use_test_source
            else (
                f'pulsesrc device="{mic_device}"'
                if mic_device and mic_device != "default"
                else "pulsesrc"
            )
        )
        sink_desc = (
            "pulsesink buffer-time=40000 latency-time=10000"
            if loopback
            else "fakesink"
        )
        desc = (
            f"{src_desc} ! audioconvert ! audioresample ! "
            f"level name=lvl interval=50000000 post-messages=true ! {sink_desc}"
        )
        pipe = Gst.parse_launch(desc)
        bus = pipe.get_bus()
        bus.add_signal_watch()
        self._bus_watch_id = bus.connect("message::element", self._on_element_msg)
        self._pipeline = pipe
        pipe.set_state(Gst.State.PLAYING)

        if loopback:
            self._auto_stop_id = GLib.timeout_add_seconds(
                LOOPBACK_AUTO_STOP_S, self._on_auto_timeout
            )

    def stop(self) -> None:
        """Stop VU meter / loopback and release microphone."""
        if self._auto_stop_id is not None:
            GLib.source_remove(self._auto_stop_id)
            self._auto_stop_id = None
        if self._pipeline:
            bus = self._pipeline.get_bus()
            if self._bus_watch_id:
                bus.disconnect(self._bus_watch_id)
                self._bus_watch_id = 0
            bus.remove_signal_watch()
            self._pipeline.set_state(Gst.State.NULL)
            self._pipeline = None
        was_loopback = self._loopback_active
        self._loopback_active = False
        if was_loopback and self._on_loopback_stopped:
            self._on_loopback_stopped()

    def _on_auto_timeout(self) -> bool:
        self._auto_stop_id = None
        self.stop()
        return False

    def _on_element_msg(self, _bus: Gst.Bus, msg: Gst.Message) -> None:
        st = msg.get_structure()
        if not st or st.get_name() != "level":
            return
        rms_list = st.get_value("rms")
        if not rms_list:
            return
        rms_db = float(max(rms_list))
        # Normalize -60..0 dBFS to 0.0..1.0
        norm = max(0.0, min(1.0, (rms_db + 60.0) / 60.0))
        if self._on_level:
            GLib.idle_add(self._on_level, norm)
        if self._loopback_active and self._feedback.feed(rms_db):
            logger.warning("Feedback detected (%.1f dBFS); cutting loopback.", rms_db)
            GLib.idle_add(self._handle_feedback_cutoff)

    def _handle_feedback_cutoff(self) -> bool:
        self.stop()
        if self._on_feedback:
            self._on_feedback()
        return False


def record_and_playback_sample(mic_device: str = "default", duration_s: int = 5) -> Path:
    """Safe alternative to live loopback: record 5s WAV and play it back."""
    Gst.init(None)
    tmp = Path(tempfile.gettempdir()) / "linuxrec_mic_test.wav"
    src = f'pulsesrc device="{mic_device}"' if mic_device and mic_device != "default" else "pulsesrc"
    pipe = Gst.parse_launch(f'{src} ! audioconvert ! wavenc ! filesink location="{tmp}"')
    pipe.set_state(Gst.State.PLAYING)

    def _finish() -> bool:
        pipe.send_event(Gst.Event.new_eos())
        pipe.get_bus().timed_pop_filtered(2 * Gst.SECOND, Gst.MessageType.EOS)
        pipe.set_state(Gst.State.NULL)
        play = Gst.parse_launch(f'filesrc location="{tmp}" ! wavparse ! audioconvert ! pulsesink')
        play.set_state(Gst.State.PLAYING)
        GLib.timeout_add_seconds(duration_s + 1, lambda: (play.set_state(Gst.State.NULL), False)[1])
        return False

    GLib.timeout_add_seconds(duration_s, _finish)
    return tmp
