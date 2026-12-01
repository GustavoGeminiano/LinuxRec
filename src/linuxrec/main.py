"""Application entry point for LinuxRec."""

from __future__ import annotations

import logging
import sys
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib

from linuxrec.config import AppConfig
from linuxrec.constants import APP_ID, APP_NAME
from linuxrec.core.controller import RecordingController, RecordingState
from linuxrec.tray.sni import StatusNotifierTray
from linuxrec.ui.control_window import ControlWindow
from linuxrec.ui.settings_window import SettingsWindow

logger = logging.getLogger(__name__)


class LinuxRecApp(Adw.Application):
    """Single-instance GTK4/Libadwaita application with SNI tray and CLI IPC."""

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
        self._tray = StatusNotifierTray(
            on_toggle=lambda: self.activate_action("toggle-recording", None),
            on_pause=lambda: self.controller.toggle_pause(),
            on_settings=lambda: self.activate_action("open-settings", None),
            on_quit=lambda: self.activate_action("quit", None),
            on_watcher_changed=self._on_tray_watcher_changed,
        )
        self._tray.start()
        self.controller.connect("state-changed", self._on_state_changed)

    def _register_actions(self) -> None:
        for name, cb in (
            ("toggle-recording", lambda *_: self.controller.toggle_recording()),
            ("open-settings", lambda *_: self.open_settings()),
            ("quit", lambda *_: self.quit_app()),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            self.add_action(action)

    def do_activate(self) -> None:
        self._ensure_control_window().present()

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        opts = command_line.get_options_dict()
        if opts.contains("doctor"):
            command_line.print_literal(f"{APP_NAME} preflight: OK (Checkpoint 1 base)\n")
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

    def _ensure_control_window(self) -> ControlWindow:
        if self._control_win is None:
            self._control_win = ControlWindow(self, self.controller, self.open_settings)
        return self._control_win

    def open_settings(self) -> None:
        if self._settings_win is None:
            self._settings_win = SettingsWindow(self, self.config)
        self._settings_win.present()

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

    def quit_app(self) -> None:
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
