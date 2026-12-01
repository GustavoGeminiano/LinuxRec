"""Headless GStreamer pipeline tests (MP4/MKV/WebM/MOV + crash-safe .part recovery)."""

import os
import tempfile
import time
import unittest
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

from linuxrec.config import AppConfig
from linuxrec.media.encoders import select_codecs
from linuxrec.media.pipeline import RecordingPipeline, VideoSourceSpec, find_orphan_parts
from linuxrec.media.preflight import run_preflight


def _verify_playable_media(path: Path) -> bool:
    """Decode the first frames of `path` using GStreamer decodebin to confirm integrity."""
    Gst.init(None)
    escaped = str(path).replace("\\", "\\\\").replace('"', '\\"')
    pipe = Gst.parse_launch(f'filesrc location="{escaped}" ! decodebin ! fakesink')
    pipe.set_state(Gst.State.PAUSED)
    bus = pipe.get_bus()
    msg = bus.timed_pop_filtered(
        5 * Gst.SECOND, Gst.MessageType.ASYNC_DONE | Gst.MessageType.ERROR
    )
    pipe.set_state(Gst.State.NULL)
    return msg is not None and msg.type == Gst.MessageType.ASYNC_DONE


class TestPipelineHeadless(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.preflight = run_preflight()

    def test_mp4_two_stage_remux_and_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                output_format="mp4",
                fps=30,
                output_dir=tmp,
                record_mic=False,
                record_system_audio=False,
            )
            codecs = select_codecs("mp4", self.preflight)
            pipe = RecordingPipeline(
                cfg,
                codecs,
                VideoSourceSpec(kind="test", test_width=320, test_height=240),
                include_audio_test=True,
            )
            pipe.build_and_start()
            time.sleep(1.2)
            out = pipe.stop()

            self.assertTrue(out.exists())
            self.assertEqual(out.suffix, ".mp4")
            self.assertGreater(out.stat().st_size, 1024)
            self.assertFalse(pipe.part_path.exists())
            self.assertTrue(_verify_playable_media(out))

    def test_fragmented_part_survives_abrupt_kill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(output_format="mp4", fps=30, output_dir=tmp)
            codecs = select_codecs("mp4", self.preflight)
            pipe = RecordingPipeline(
                cfg,
                codecs,
                VideoSourceSpec(kind="test", test_width=320, test_height=240),
            )
            pipe.build_and_start()
            time.sleep(2.4)
            # Simulate abrupt stop without EOS (crash)
            if pipe._pipeline:
                pipe._pipeline.set_state(Gst.State.NULL)
                pipe._pipeline = None

            self.assertTrue(pipe.part_path.exists())
            self.assertGreater(pipe.part_path.stat().st_size, 1024)
            # Note: part_path starts with '.' so find_orphan_parts checks LinuxRec_*.part;
            # verify fragmented MP4 itself is playable!
            self.assertTrue(_verify_playable_media(pipe.part_path))

            # Also verify find_orphan_parts detects visible .part files
            visible_part = Path(tmp) / "LinuxRec_2026-01-01_00-00-00.part"
            os.replace(pipe.part_path, visible_part)
            self.assertEqual(find_orphan_parts(Path(tmp)), [visible_part])
