"""Tests for Webcam PiP geometry/composition, X11 fallback detection, and GlobalShortcuts."""

import os
import tempfile
import time
import unittest

from linuxrec.config import AppConfig
from linuxrec.media.encoders import select_codecs
from linuxrec.media.pipeline import RecordingPipeline, VideoSourceSpec, compute_pip_geometry
from linuxrec.media.preflight import run_preflight
from linuxrec.media.x11_source import is_x11_session
from tests.test_pipeline_headless import _verify_playable_media


class TestPipAndX11(unittest.TestCase):
    def test_pip_geometry_corners_and_sizes(self) -> None:
        x, y, w, h = compute_pip_geometry(1920, 1080, "bottom-right", "medium", margin=24)
        self.assertEqual(w % 2, 0)
        self.assertEqual(h % 2, 0)
        self.assertEqual(x + w + 24, 1920)
        self.assertEqual(y + h + 24, 1080)

        x2, y2, w2, _ = compute_pip_geometry(1920, 1080, "top-left", "small", margin=20)
        self.assertEqual((x2, y2), (20, 20))
        self.assertLess(w2, w)

    def test_x11_session_detection(self) -> None:
        prev = os.environ.get("XDG_SESSION_TYPE")
        try:
            os.environ["XDG_SESSION_TYPE"] = "x11"
            self.assertTrue(is_x11_session())
            os.environ["XDG_SESSION_TYPE"] = "wayland"
            self.assertFalse(is_x11_session())
        finally:
            if prev is None:
                os.environ.pop("XDG_SESSION_TYPE", None)
            else:
                os.environ["XDG_SESSION_TYPE"] = prev

    def test_headless_webcam_pip_mp4(self) -> None:
        preflight = run_preflight()
        codecs = select_codecs("mp4", preflight)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                output_format="mp4",
                fps=30,
                output_dir=tmp,
                webcam_enabled=True,
                webcam_mirror=True,
                record_mic=False,
                record_system_audio=False,
            )
            pipe = RecordingPipeline(
                cfg,
                codecs,
                VideoSourceSpec(kind="test", test_width=640, test_height=360),
                include_webcam_test=True,
            )
            pipe.build_and_start()
            time.sleep(1.0)
            out = pipe.stop()
            self.assertTrue(out.exists())
            self.assertTrue(_verify_playable_media(out))
