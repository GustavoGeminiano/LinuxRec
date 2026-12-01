"""Tests for RecordingController state machine and idempotent --toggle."""

import unittest

from linuxrec.config import AppConfig
from linuxrec.core.controller import RecordingController, RecordingState


class TestRecordingController(unittest.TestCase):
    def test_toggle_semantics_and_idempotency(self) -> None:
        cfg = AppConfig()
        ctrl = RecordingController(cfg)
        self.assertEqual(ctrl.state, RecordingState.IDLE)

        # First toggle starts selecting source
        res1 = ctrl.toggle_recording()
        self.assertEqual(res1, "starting")
        self.assertEqual(ctrl.state, RecordingState.SELECTING_SOURCE)
        sid = ctrl.active_session_id
        self.assertIsNotNone(sid)

        # Second toggle while selecting returns in_progress without new session
        res2 = ctrl.toggle_recording()
        self.assertEqual(res2, "starting_in_progress")
        self.assertEqual(ctrl.active_session_id, sid)

        # Advance to RECORDING -> PAUSED -> RECORDING -> FINALIZING
        self.assertTrue(ctrl.transition_to(RecordingState.RECORDING, session_id=sid))
        self.assertTrue(ctrl.toggle_pause())
        self.assertEqual(ctrl.state, RecordingState.PAUSED)
        self.assertTrue(ctrl.toggle_pause())
        self.assertEqual(ctrl.state, RecordingState.RECORDING)

        # Toggle stops recording
        self.assertEqual(ctrl.toggle_recording(), "stopping")
        self.assertEqual(ctrl.state, RecordingState.FINALIZING)

        # Toggle while finalizing reports saving
        self.assertEqual(ctrl.toggle_recording(), "saving")
        self.assertFalse(ctrl.stop_recording())

        # Stale session callback ignored
        self.assertFalse(ctrl.transition_to(RecordingState.ERROR, session_id=sid + 99))
        ctrl.notify_finished("/tmp/out.mp4", session_id=sid)
        self.assertEqual(ctrl.state, RecordingState.IDLE)
