"""Tests for Gst.DeviceMonitor, AudioMonitor VU meter, and feedback cutoff."""

import unittest

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib

from linuxrec.media.audio_monitor import AudioMonitor, FeedbackDetector
from linuxrec.media.devices import list_devices


class TestAudioMonitor(unittest.TestCase):
    def test_feedback_detector_sustained_vs_transient(self) -> None:
        det = FeedbackDetector(threshold_db=-6.0, sustain_s=0.5)
        self.assertFalse(det.feed(-3.0, now=1.0))
        self.assertFalse(det.feed(-3.0, now=1.3))
        self.assertFalse(det.feed(-20.0, now=1.4))  # drops -> resets
        self.assertFalse(det.feed(-2.0, now=2.0))
        self.assertTrue(det.feed(-2.0, now=2.6))    # sustained > 0.5s -> triggers

    def test_vu_meter_receives_levels_from_audiotestsrc(self) -> None:
        levels: list[float] = []
        loop = GLib.MainLoop()

        def _on_level(val: float) -> bool:
            levels.append(val)
            if len(levels) >= 3:
                loop.quit()
            return False

        mon = AudioMonitor(on_level=_on_level)
        mon.start(loopback=False, use_test_source=True)
        GLib.timeout_add_seconds(3, lambda: (loop.quit(), False)[1])
        try:
            loop.run()
        finally:
            mon.stop()

        self.assertGreaterEqual(len(levels), 1)
        self.assertTrue(all(0.0 <= v <= 1.0 for v in levels))

    def test_device_monitor_returns_list(self) -> None:
        devs = list_devices("Audio/Source")
        self.assertIsInstance(devs, list)
