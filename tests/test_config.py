"""Tests for configuration persistence and validation."""

import json
import tempfile
import unittest
from pathlib import Path

from linuxrec.config import AppConfig


class TestAppConfig(unittest.TestCase):
    def test_defaults_and_mp4_standard(self) -> None:
        cfg = AppConfig()
        cfg.validate()
        self.assertEqual(cfg.output_format, "mp4")
        self.assertTrue(cfg.show_cursor)
        self.assertEqual(cfg.fps, 60)

    def test_save_load_and_sanitize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = AppConfig(output_format="mkv", fps=30, countdown_seconds=5)
            cfg.save(path)

            loaded = AppConfig.load(path)
            self.assertEqual(loaded.output_format, "mkv")
            self.assertEqual(loaded.fps, 30)
            self.assertEqual(loaded.countdown_seconds, 5)

            # Corrupt values fallback cleanly
            path.write_text(json.dumps({"output_format": "avi", "fps": 999}), encoding="utf-8")
            sanitized = AppConfig.load(path)
            self.assertEqual(sanitized.output_format, "mp4")
            self.assertEqual(sanitized.fps, 60)
