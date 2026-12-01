"""Tests for output formats (MP4/MKV/WebM/MOV), pause/resume, and HiDPI region crop."""

import tempfile
import time
import unittest
from pathlib import Path

from linuxrec.config import AppConfig, RegionRect
from linuxrec.media.encoders import select_codecs
from linuxrec.media.pipeline import RecordingPipeline, VideoSourceSpec
from linuxrec.media.preflight import run_preflight
from linuxrec.ui.region_selector import compute_videocrop_bounds
from tests.test_pipeline_headless import _verify_playable_media


class TestFormatsPauseAndRegion(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.preflight = run_preflight()

    def test_region_videocrop_fractional_scale_and_even_alignment(self) -> None:
        # 150% fractional scaling: logical 1280x720 -> stream 1920x1080
        rect = RegionRect(x=101, y=51, width=401, height=301)
        top, left, right, bottom = compute_videocrop_bounds(rect, 1920, 1080, 1280, 720)
        cropped_w = 1920 - left - right
        cropped_h = 1080 - top - bottom
        self.assertEqual(cropped_w % 2, 0)
        self.assertEqual(cropped_h % 2, 0)
        self.assertGreater(cropped_w, 590)
        self.assertGreater(cropped_h, 440)

    def test_all_output_formats_and_region_crop(self) -> None:
        for fmt in ("mp4", "mkv", "webm", "mov"):
            with self.subTest(fmt=fmt), tempfile.TemporaryDirectory() as tmp:
                try:
                    codecs = select_codecs(fmt, self.preflight)
                except RuntimeError:
                    self.skipTest(f"Encoder unavailable for {fmt}")
                cfg = AppConfig(
                    output_format=fmt,
                    fps=30,
                    output_dir=tmp,
                    record_mic=False,
                    record_system_audio=False,
                )
                pipe = RecordingPipeline(
                    cfg,
                    codecs,
                    VideoSourceSpec(
                        kind="test",
                        test_width=320,
                        test_height=240,
                        region=RegionRect(x=20, y=20, width=160, height=120),
                    ),
                    include_audio_test=True,
                )
                pipe.build_and_start()
                time.sleep(0.8)
                out = pipe.stop()
                self.assertTrue(out.exists())
                self.assertEqual(out.suffix, f".{fmt}")
                self.assertTrue(_verify_playable_media(out))

    def test_pause_and_resume_produces_playable_single_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(output_format="mp4", fps=30, output_dir=tmp)
            codecs = select_codecs("mp4", self.preflight)
            pipe = RecordingPipeline(
                cfg,
                codecs,
                VideoSourceSpec(kind="test", test_width=320, test_height=240),
                include_audio_test=True,
            )
            pipe.build_and_start()
            time.sleep(0.9)
            pipe.set_paused(True)
            time.sleep(0.9)
            pipe.set_paused(False)
            time.sleep(0.9)
            out = pipe.stop()
            self.assertTrue(out.exists())
            self.assertTrue(_verify_playable_media(out))
