"""Application entry point for LinuxRec."""

from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from linuxrec.config import AppConfig, RegionRect
from linuxrec.constants import APP_ID, APP_NAME
from linuxrec.core.controller import RecordingController, RecordingState
from linuxrec.core.disk_guard import DiskGuard
from linuxrec.media.encoders import select_codecs
from linuxrec.media.pipeline import RecordingPipeline, VideoSourceSpec, find_orphan_parts
from linuxrec.media.preflight import PreflightResult, format_doctor_report, run_preflight
from linuxrec.media.x11_source import can_use_x11_fallback
from linuxrec.portal.screencast import (
    SOURCE_MONITOR,
    SOURCE_WINDOW,
    ScreenCastPortal,
    ScreenCastStream,
)
from linuxrec.portal.shortcuts import GlobalShortcutsManager
from linuxrec.tray.sni import StatusNotifierTray
from linuxrec.ui.control_window import ControlWindow
from linuxrec.ui.countdown import CountdownWindow
from linuxrec.ui.preview_window import PreviewWindow
from linuxrec.ui.region_selector import RegionSelectorWindow
from linuxrec.ui.settings_window import SettingsWindow

logger = logging.getLogger(__name__)


class LinuxRecApp(Adw.Application):
    """Single-instance GTK4/Libadwaita application with SNI tray, portal, and pipeline."""

    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        self.config = AppConfig.load()
        self.controller = RecordingController(self.config)
        self._tray: Optional[StatusNotifierTray] = None
        self._control_win: Optional[ControlWindow] = None
        self._settings_win: Optional[SettingsWindow] = None
        self._preflight: Optional[PreflightResult] = None
        self._portal: Optional[ScreenCastPortal] = None
        self._pipeline: Optional[RecordingPipeline] = None
        self._disk_guard: Optional[DiskGuard] = None
        self._held = False

        self.add_main_option(
            "toggle", ord("t"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
            "Iniciar ou parar gravação", None,
        )
        self.add_main_option(
            "settings", ord("s"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
            "Abrir janela de configurações", None,
        )
        self.add_main_option(
            "doctor", ord("d"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
            "Executar diagnóstico de ambiente e codecs", None,
        )

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        if not self._held:
            self.hold()
            self._held = True

        self._register_actions()
        self.controller.set_backend_hooks(
            on_start=self._backend_start,
            on_pause=self._backend_pause,
            on_stop=self._backend_stop,
            on_inhibit=self._backend_inhibit,
        )
        self.controller.connect("state-changed", self._on_state_changed)
        self.controller.connect("recording-finished", self._on_recording_finished)
        self.controller.connect("error-occurred", self._on_error_occurred)

        self._tray = StatusNotifierTray(
            on_toggle=lambda: self.activate_action("toggle-recording", None),
            on_pause=lambda: self.controller.toggle_pause(),
            on_settings=lambda: self.activate_action("open-settings", None),
            on_quit=lambda: self.activate_action("quit", None),
            on_watcher_changed=self._on_tray_watcher_changed,
        )
        self._tray.start()
        self._shortcuts = GlobalShortcutsManager(
            on_toggle=lambda: self.activate_action("toggle-recording", None),
            on_pause=lambda: self.controller.toggle_pause(),
        )
        self._shortcuts.bind()
        self._check_orphan_parts()

    def _register_actions(self) -> None:
        for name, cb in (
            ("toggle-recording", lambda *_: self.controller.toggle_recording()),
            ("pause-recording", lambda *_: self.controller.toggle_pause()),
            ("stop-recording", lambda *_: self.controller.stop_recording()),
            ("open-settings", lambda *_: self.open_settings()),
            ("quit", lambda *_: self.quit_app()),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            self.add_action(action)

        for name, cb in (
            ("open-file", lambda _a, p: Gio.AppInfo.launch_default_for_uri(Path(p.unpack()).as_uri(), None)),
            ("open-folder", lambda _a, p: Gio.AppInfo.launch_default_for_uri(Path(p.unpack()).parent.as_uri(), None)),
            ("trim-file", lambda _a, p: self.open_preview(Path(p.unpack()))),
        ):
            action = Gio.SimpleAction.new(name, GLib.VariantType.new("s"))
            action.connect("activate", cb)
            self.add_action(action)

    def do_activate(self) -> None:
        self._ensure_control_window().present()

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        opts = command_line.get_options_dict()
        if opts.contains("doctor"):
            self._preflight = run_preflight()
            command_line.print_literal(format_doctor_report(self._preflight) + "\n")
            self.quit_app()
            return 0
        if opts.contains("toggle"):
            result = self.controller.toggle_recording()
            command_line.print_literal(f"toggle:{result}\n")
            return 0
        if opts.contains("settings"):
            self.open_settings()
            return 0
        self.activate()
        return 0

    def _ensure_preflight(self) -> PreflightResult:
        if self._preflight is None:
            self._preflight = run_preflight()
        return self._preflight

    def _backend_start(self, session_id: int) -> None:
        try:
            preflight = self._ensure_preflight()
            codecs = select_codecs(
                self.config.output_format,
                preflight,
                hardware_accel=self.config.hardware_accel,
            )
        except Exception as exc:
            self.controller.notify_error(str(exc), session_id=session_id)
            return

        src_types = SOURCE_WINDOW if self.config.capture_mode == "window" else SOURCE_MONITOR
        self._portal = ScreenCastPortal()
        self._portal.start_screencast(
            source_types=src_types,
            show_cursor=self.config.show_cursor,
            restore_token=self.config.portal_restore_token,
            on_ready=lambda stream: self._on_portal_ready(session_id, codecs, stream),
            on_cancelled=lambda: self.controller.transition_to(RecordingState.IDLE, session_id=session_id),
            on_error=lambda err: self._on_portal_error(session_id, codecs, err),
            on_session_closed=lambda: self.controller.stop_recording(session_id=session_id),
        )

    def _on_portal_error(self, session_id: int, codecs, err: str) -> None:
        if can_use_x11_fallback():
            logger.info("Portal unavailable under X11 (%s); falling back to ximagesrc.", err)
            stream = ScreenCastStream(node_id=0, pipewire_fd=-1, width=0, height=0, session_handle="")
            self._begin_countdown_and_record(session_id, codecs, stream, None, 0, 0, source_kind="x11")
            return
        self.controller.notify_error(err, session_id=session_id)

    def _on_portal_ready(self, session_id: int, codecs, stream: ScreenCastStream) -> None:
        if stream.restore_token and stream.restore_token != self.config.portal_restore_token:
            self.config.portal_restore_token = stream.restore_token
            self.config.save()

        if self.config.capture_mode == "region":
            self.controller.transition_to(RecordingState.SELECTING_REGION, session_id=session_id)
            selector = RegionSelectorWindow(
                texture=None,
                stream_width=stream.width,
                stream_height=stream.height,
                on_selected=lambda rect, lw, lh: self._after_region(
                    session_id, codecs, stream, rect, lw, lh
                ),
                on_cancelled=lambda: self._cancel_before_record(session_id),
            )
            selector.present()
            return

        self._begin_countdown_and_record(session_id, codecs, stream, None, 0, 0)

    def _after_region(
        self,
        session_id: int,
        codecs,
        stream: ScreenCastStream,
        rect: RegionRect,
        logical_w: int,
        logical_h: int,
    ) -> None:
        self.config.last_region = {
            "x": rect.x,
            "y": rect.y,
            "width": rect.width,
            "height": rect.height,
        }
        self.config.save()
        self._begin_countdown_and_record(session_id, codecs, stream, rect, logical_w, logical_h)

    def _cancel_before_record(self, session_id: int) -> None:
        self._cleanup_media()
        self.controller.transition_to(RecordingState.IDLE, session_id=session_id)

    def _begin_countdown_and_record(
        self,
        session_id: int,
        codecs,
        stream: ScreenCastStream,
        region: Optional[RegionRect],
        logical_w: int,
        logical_h: int,
        source_kind: str = "pipewire",
    ) -> None:
        # Minimize open windows so they don't appear in the video
        if self._settings_win and self._settings_win.is_visible():
            self._settings_win.minimize()
        if self._control_win and self._control_win.is_visible():
            self._control_win.minimize()

        remaining = self.config.countdown_seconds
        if remaining <= 0:
            self._start_pipeline_now(session_id, codecs, stream, region, logical_w, logical_h, source_kind)
            return

        self.controller.transition_to(RecordingState.COUNTDOWN, session_id=session_id)
        if self._tray:
            self._tray.update_state(RecordingState.COUNTDOWN, tooltip=f"{APP_NAME} — Iniciando em {remaining}s...")

        countdown = CountdownWindow(
            remaining,
            on_done=lambda: self._start_pipeline_now(
                session_id, codecs, stream, region, logical_w, logical_h, source_kind
            ),
            on_cancel=lambda: self._cancel_before_record(session_id),
        )
        countdown.start()

    def _start_pipeline_now(
        self,
        session_id: int,
        codecs,
        stream: ScreenCastStream,
        region: Optional[RegionRect],
        logical_w: int,
        logical_h: int,
        source_kind: str = "pipewire",
    ) -> None:
        source = VideoSourceSpec(
            kind=source_kind,
            pipewire_fd=stream.pipewire_fd,
            pipewire_node_id=stream.node_id,
            stream_width=stream.width,
            stream_height=stream.height,
            logical_width=logical_w,
            logical_height=logical_h,
            region=region,
        )
        try:
            self._pipeline = RecordingPipeline(
                self.config,
                codecs,
                source,
                on_eos=lambda path: self.controller.notify_finished(str(path), session_id=session_id),
                on_error=lambda err: self.controller.notify_error(err, session_id=session_id),
            )
            self._pipeline.build_and_start()
            self._disk_guard = DiskGuard(
                Path(self.config.output_dir),
                on_low_disk=lambda: self.controller.stop_recording(session_id=session_id),
            )
            self._disk_guard.start()
            self.controller.transition_to(RecordingState.RECORDING, session_id=session_id)
            self._send_recording_notification()
        except Exception as exc:
            self._cleanup_media()
            self.controller.notify_error(str(exc), session_id=session_id)

    def _send_recording_notification(self) -> None:
        notif = Gio.Notification.new("Gravando tela")
        notif.set_body(f"Formato: {self.config.output_format.upper()}")
        notif.add_button("Pausar / Retomar", "app.pause-recording")
        notif.add_button("Parar", "app.stop-recording")
        self.send_notification("recording-active", notif)

    def _backend_pause(self, paused: bool) -> None:
        if self._pipeline:
            self._pipeline.set_paused(paused)

    def _backend_stop(self, session_id: int) -> None:
        def _close_portal() -> None:
            if self._portal:
                GLib.idle_add(lambda p=self._portal: (p.close(), False)[1])
                self._portal = None

        def _worker() -> None:
            try:
                final_path = (
                    self._pipeline.stop(on_before_null=_close_portal)
                    if self._pipeline
                    else Path("")
                )
                GLib.idle_add(self._after_stop, session_id, str(final_path), None)
            except Exception as exc:
                logger.exception("Error while stopping recording")
                GLib.idle_add(self._after_stop, session_id, "", str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _after_stop(self, session_id: int, final_path: str, error: Optional[str]) -> bool:
        self._cleanup_media()
        if error:
            self.controller.notify_error(error, session_id=session_id)
        else:
            self.controller.notify_finished(final_path, session_id=session_id)
        return False

    def _cleanup_media(self) -> None:
        if self._disk_guard:
            self._disk_guard.stop()
            self._disk_guard = None
        if self._portal:
            self._portal.close()
            self._portal = None
        self._pipeline = None

    def _backend_inhibit(self, active: bool) -> int:
        if active:
            return self.inhibit(
                self._control_win or self._settings_win,
                Gtk.ApplicationInhibitFlags.IDLE | Gtk.ApplicationInhibitFlags.SUSPEND,
                "Gravação de tela em andamento",
            )
        return 0

    def _check_orphan_parts(self) -> None:
        orphans = find_orphan_parts(Path(self.config.output_dir))
        if orphans:
            notif = Gio.Notification.new("Gravação anterior encontrada")
            notif.set_body(
                f"Arquivo temporário recuperável em {orphans[-1].name}."
            )
            self.send_notification("orphan-part", notif)

    def _ensure_control_window(self) -> ControlWindow:
        if self._control_win is None:
            self._control_win = ControlWindow(self, self.controller, self.open_settings)
        return self._control_win

    def open_settings(self) -> None:
        if self._settings_win is None:
            self._settings_win = SettingsWindow(self, self.config)
        self._settings_win.present()

    def open_preview(self, video_path: Path) -> None:
        if video_path.exists():
            PreviewWindow(self, video_path).present()

    def _on_tray_watcher_changed(self, available: bool) -> None:
        if not available:
            win = self._ensure_control_window()
            win.set_tray_missing_banner(True)
            win.present()
        elif self._control_win is not None:
            self._control_win.set_tray_missing_banner(False)

    def _on_state_changed(self, _ctrl: RecordingController, _old: str, new_state: str) -> None:
        if self._tray:
            self._tray.update_state(RecordingState(new_state))

    def _on_recording_finished(self, _ctrl: RecordingController, path: str) -> None:
        self.withdraw_notification("recording-active")
        notif = Gio.Notification.new("Gravação salva")
        notif.set_body(path or "Vídeo salvo")
        if path:
            v = GLib.Variant("s", path)
            notif.add_button_with_target("Abrir", "app.open-file", v)
            notif.add_button_with_target("Cortar", "app.trim-file", v)
            notif.add_button_with_target("Pasta", "app.open-folder", v)
        self.send_notification("recording-saved", notif)
        if self.config.open_preview_on_stop and path:
            self.open_preview(Path(path))

    def _on_error_occurred(self, _ctrl: RecordingController, message: str) -> None:
        notif = Gio.Notification.new("Erro no LinuxRec")
        notif.set_body(message)
        self.send_notification("recording-error", notif)

    def quit_app(self) -> None:
        self._cleanup_media()
        if self._tray:
            self._tray.stop()
        if self._held:
            self.release()
            self._held = False
        self.quit()


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    app = LinuxRecApp()
    return app.run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
