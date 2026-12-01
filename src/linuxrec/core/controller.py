"""Central recording state machine and lifecycle controller."""

from __future__ import annotations

import logging
from enum import Enum
from typing import Callable, Optional

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib, GObject

from linuxrec.config import AppConfig

logger = logging.getLogger(__name__)


class RecordingState(str, Enum):
    """Explicit lifecycle states for a recording session."""

    IDLE = "idle"
    SELECTING_SOURCE = "selecting_source"
    SELECTING_REGION = "selecting_region"
    COUNTDOWN = "countdown"
    RECORDING = "recording"
    PAUSED = "paused"
    FINALIZING = "finalizing"
    ERROR = "error"


_ALLOWED_TRANSITIONS: dict[RecordingState, set[RecordingState]] = {
    RecordingState.IDLE: {RecordingState.SELECTING_SOURCE, RecordingState.ERROR},
    RecordingState.SELECTING_SOURCE: {
        RecordingState.SELECTING_REGION,
        RecordingState.COUNTDOWN,
        RecordingState.RECORDING,
        RecordingState.IDLE,
        RecordingState.ERROR,
    },
    RecordingState.SELECTING_REGION: {
        RecordingState.COUNTDOWN,
        RecordingState.RECORDING,
        RecordingState.IDLE,
        RecordingState.ERROR,
    },
    RecordingState.COUNTDOWN: {
        RecordingState.RECORDING,
        RecordingState.IDLE,
        RecordingState.ERROR,
    },
    RecordingState.RECORDING: {
        RecordingState.PAUSED,
        RecordingState.FINALIZING,
        RecordingState.ERROR,
        RecordingState.IDLE,
    },
    RecordingState.PAUSED: {
        RecordingState.RECORDING,
        RecordingState.FINALIZING,
        RecordingState.ERROR,
        RecordingState.IDLE,
    },
    RecordingState.FINALIZING: {
        RecordingState.IDLE,
        RecordingState.ERROR,
    },
    RecordingState.ERROR: {
        RecordingState.IDLE,
        RecordingState.SELECTING_SOURCE,
    },
}


class RecordingController(GObject.Object):
    """Coordinates UI, Tray, Portal, and Media Pipeline on the GLib main loop."""

    __gsignals__ = {
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
        "status-message": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "recording-finished": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "error-occurred": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self._state = RecordingState.IDLE
        self._session_seq = 0
        self._active_session_id: Optional[int] = None
        self._on_start_backend: Optional[Callable[[int], None]] = None
        self._on_pause_backend: Optional[Callable[[bool], None]] = None
        self._on_stop_backend: Optional[Callable[[int], None]] = None
        self._inhibit_cookie: int = 0
        self._inhibit_cb: Optional[Callable[[bool], int]] = None

    @property
    def state(self) -> RecordingState:
        return self._state

    @property
    def active_session_id(self) -> Optional[int]:
        return self._active_session_id

    def set_backend_hooks(
        self,
        *,
        on_start: Optional[Callable[[int], None]] = None,
        on_pause: Optional[Callable[[bool], None]] = None,
        on_stop: Optional[Callable[[int], None]] = None,
        on_inhibit: Optional[Callable[[bool], int]] = None,
    ) -> None:
        """Attach backend callbacks (portal/pipeline/inhibit)."""
        self._on_start_backend = on_start
        self._on_pause_backend = on_pause
        self._on_stop_backend = on_stop
        self._inhibit_cb = on_inhibit

    def transition_to(self, new_state: RecordingState, session_id: Optional[int] = None) -> bool:
        """Transition to `new_state` if valid and owned by the current session."""
        if session_id is not None and self._active_session_id is not None and session_id != self._active_session_id:
            logger.debug("Ignoring stale session %s callback (active=%s)", session_id, self._active_session_id)
            return False

        if new_state == self._state:
            return True

        allowed = _ALLOWED_TRANSITIONS.get(self._state, set())
        if new_state not in allowed:
            logger.warning("Blocked invalid transition %s -> %s", self._state.value, new_state.value)
            return False

        old = self._state
        self._state = new_state
        if new_state == RecordingState.IDLE:
            self._active_session_id = None
            self._set_inhibit(False)
        elif new_state == RecordingState.RECORDING:
            self._set_inhibit(True)

        logger.info("State: %s -> %s", old.value, new_state.value)
        self.emit("state-changed", old.value, new_state.value)
        return True

    def _set_inhibit(self, active: bool) -> None:
        if not self._inhibit_cb:
            return
        if active and self._inhibit_cookie == 0:
            self._inhibit_cookie = self._inhibit_cb(True)
        elif not active and self._inhibit_cookie != 0:
            self._inhibit_cb(False)
            self._inhibit_cookie = 0

    def toggle_recording(self) -> str:
        """Idempotent entry point for CLI `--toggle`, Tray, and GlobalShortcuts."""
        if self._state in (RecordingState.IDLE, RecordingState.ERROR):
            self.start_recording()
            return "starting"

        if self._state in (
            RecordingState.SELECTING_SOURCE,
            RecordingState.SELECTING_REGION,
            RecordingState.COUNTDOWN,
        ):
            self.emit("status-message", "Starting in progress")
            return "starting_in_progress"

        if self._state in (RecordingState.RECORDING, RecordingState.PAUSED):
            self.stop_recording()
            return "stopping"

        if self._state == RecordingState.FINALIZING:
            self.emit("status-message", "Saving recording")
            return "saving"

        return "busy"

    def start_recording(self) -> Optional[int]:
        """Begin a new recording session if idle."""
        if self._state not in (RecordingState.IDLE, RecordingState.ERROR):
            logger.info("Ignoring start_recording while in state %s", self._state.value)
            return None

        self._session_seq += 1
        sid = self._session_seq
        self._active_session_id = sid
        self.transition_to(RecordingState.SELECTING_SOURCE, session_id=sid)

        if self._on_start_backend:
            GLib.idle_add(self._on_start_backend, sid)
        return sid

    def toggle_pause(self) -> bool:
        """Pause or resume an active recording."""
        if self._state == RecordingState.RECORDING:
            if self.transition_to(RecordingState.PAUSED):
                if self._on_pause_backend:
                    self._on_pause_backend(True)
                return True
        elif self._state == RecordingState.PAUSED:
            if self.transition_to(RecordingState.RECORDING):
                if self._on_pause_backend:
                    self._on_pause_backend(False)
                return True
        return False

    def stop_recording(self, session_id: Optional[int] = None) -> bool:
        """Idempotent stop for Tray, CLI, GNOME Shell Stop Sharing, or PrepareForSleep."""
        if session_id is not None and self._active_session_id is not None and session_id != self._active_session_id:
            return False

        if self._state in (RecordingState.IDLE, RecordingState.FINALIZING):
            return False

        sid = self._active_session_id
        if self._state in (
            RecordingState.SELECTING_SOURCE,
            RecordingState.SELECTING_REGION,
            RecordingState.COUNTDOWN,
        ):
            self.transition_to(RecordingState.IDLE, session_id=sid)
            return True

        if self._state in (RecordingState.RECORDING, RecordingState.PAUSED):
            if self.transition_to(RecordingState.FINALIZING, session_id=sid):
                if self._on_stop_backend and sid is not None:
                    GLib.idle_add(self._on_stop_backend, sid)
                return True
        return False

    def notify_finished(self, output_path: str, session_id: Optional[int] = None) -> None:
        """Called by backend when remux/finalization completes."""
        if self.transition_to(RecordingState.IDLE, session_id=session_id):
            self.emit("recording-finished", output_path)

    def notify_error(self, message: str, session_id: Optional[int] = None) -> None:
        """Called by backend on fatal error."""
        if self.transition_to(RecordingState.ERROR, session_id=session_id):
            self.emit("error-occurred", message)
