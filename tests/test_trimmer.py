"""Tests for non-destructive video trimming and duration probing."""

import tempfile
import time
import unittest
from pathlib import Path

from linuxrec.config import AppConfig
from linuxrec.media.encoders import select_codecs
from linuxrec.media.pipeline import RecordingPipeline, VideoSourceSpec
from linuxrec.media.preflight import run_preflight
from linuxrec.media.trimmer import probe_duration_seconds, trim_video
from tests.test_pipeline_headless import _verify_playable_media


class TestTrimmer(unittest.TestCase):
    def test_trim_mp4_preserves_original_and_shortens_duration(self) -> None:
        preflight = run_preflight()
        codecs = select_codecs("mp4", preflight)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                output_format="mp4",
                fps=30,
                output_dir=tmp,
                record_mic=False,
                record_system_audio=False,
            )
            pipe = RecordingPipeline(
                cfg,
                codecs,
                VideoSourceSpec(kind="test", test_width=320, test_height=240),
                include_audio_test=True,
            )
            pipe.build_and_start()
            time.sleep(2.4)
            orig = pipe.stop()

            orig_dur = probe_duration_seconds(orig)
            self.assertGreater(orig_dur, 1.5)

            trimmed = trim_video(orig, 0.4, 1.4)
            self.assertTrue(trimmed.exists())
            self.assertIn("_cortado", trimmed.stem)
            self.assertTrue(orig.exists())
            self.assertTrue(_verify_playable_media(trimmed))

            trim_dur = probe_duration_seconds(trimmed)
            self.assertGreater(trim_dur, 0.5)
            self.assertLess(trim_dur, orig_dur)
