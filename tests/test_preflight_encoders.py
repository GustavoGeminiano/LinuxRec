"""Tests for subprocess encoder preflight and codec cascade."""

import unittest

from linuxrec.media.encoders import select_codecs
from linuxrec.media.preflight import PreflightResult, format_doctor_report, run_preflight


class TestPreflightAndEncoders(unittest.TestCase):
    def test_real_preflight_on_host(self) -> None:
        res = run_preflight()
        self.assertTrue(res.available_core.get("mp4mux"))
        self.assertTrue(res.can_record_mp4)
        report = format_doctor_report(res)
        self.assertIn("MP4 Ready      : YES", report)

        selected = select_codecs("mp4", res)
        self.assertEqual(selected.profile.extension, ".mp4")
        self.assertTrue(len(selected.video_encoder) > 0)

    def test_cpu_override_and_fallback_cascade(self) -> None:
        fake = PreflightResult(
            working_video_encoders=["vah264enc", "openh264enc", "vp9enc"],
            working_audio_encoders=["avenc_aac", "opusenc"],
            available_core={"mp4mux": True},
        )
        cpu_only = select_codecs("mp4", fake, hardware_accel="cpu")
        self.assertEqual(cpu_only.video_encoder, "openh264enc")

        webm = select_codecs("webm", fake)
        self.assertEqual(webm.video_encoder, "vp9enc")
        self.assertEqual(webm.audio_encoder, "opusenc")
