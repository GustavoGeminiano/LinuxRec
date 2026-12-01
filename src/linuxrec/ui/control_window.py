"""Compact control window used as fallback when no System Tray watcher exists."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from linuxrec.constants import APP_NAME
from linuxrec.core.controller import RecordingController, RecordingState


class ControlWindow(Adw.ApplicationWindow):
    """Quick-access mini window for recording, pausing, and opening settings."""

    def __init__(
        self,
        app: Adw.Application,
        controller: RecordingController,
        on_open_settings: Callable[[], None],
    ) -> None:
        super().__init__(application=app, title=APP_NAME)
        self._controller = controller
        self._on_open_settings = on_open_settings

        self.set_default_size(360, -1)
        self.set_resizable(False)
        self.connect("close-request", self._on_close_request)

        toolbar_view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        settings_btn = Gtk.Button(icon_name="emblem-system-symbolic", tooltip_text="Configurações")
        settings_btn.connect("clicked", lambda *_: self._on_open_settings())
        header.pack_end(settings_btn)
        toolbar_view.add_top_bar(header)

        self._banner = Adw.Banner(
            title="Bandeja do sistema indisponível neste ambiente. Use esta janela para gravar."
        )
        self._banner.set_revealed(False)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(16)
        content.set_margin_bottom(16)
        content.set_margin_start(16)
        content.set_margin_end(16)

        self._status_label = Gtk.Label(label="Pronto para gravar (MP4)")
        self._status_label.add_css_class("title-4")
        content.append(self._status_label)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, homogeneous=True)
        self._record_btn = Gtk.Button(label="Gravar")
        self._record_btn.add_css_class("suggested-action")
        self._record_btn.add_css_class("pill")
        self._record_btn.connect("clicked", lambda *_: self._controller.toggle_recording())

        self._pause_btn = Gtk.Button(label="Pausar")
        self._pause_btn.add_css_class("pill")
        self._pause_btn.set_sensitive(False)
        self._pause_btn.connect("clicked", lambda *_: self._controller.toggle_pause())

        btn_box.append(self._record_btn)
        btn_box.append(self._pause_btn)
        content.append(btn_box)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.append(self._banner)
        outer.append(content)
        toolbar_view.set_content(outer)
        self.set_content(toolbar_view)

        self._controller.connect("state-changed", self._on_state_changed)
        self._sync_ui(self._controller.state)

    def set_tray_missing_banner(self, missing: bool) -> None:
        self._banner.set_revealed(missing)

    def _on_close_request(self, *_args) -> bool:
        # Hide instead of destroying so tray/app.hold() keeps running
        self.set_visible(False)
        return True

    def _on_state_changed(self, _ctrl: RecordingController, _old: str, new_state: str) -> None:
        self._sync_ui(RecordingState(new_state))

    def _sync_ui(self, state: RecordingState) -> None:
        fmt = self._controller.config.output_format.upper()
        if state == RecordingState.RECORDING:
            self._status_label.set_text(f"Gravando ({fmt})...")
            self._record_btn.set_label("Parar")
            self._record_btn.remove_css_class("suggested-action")
            self._record_btn.add_css_class("destructive-action")
            self._pause_btn.set_label("Pausar")
            self._pause_btn.set_sensitive(True)
        elif state == RecordingState.PAUSED:
            self._status_label.set_text("Gravação pausada")
            self._record_btn.set_label("Parar")
            self._pause_btn.set_label("Retomar")
            self._pause_btn.set_sensitive(True)
        elif state == RecordingState.FINALIZING:
            self._status_label.set_text("Salvando vídeo...")
            self._record_btn.set_sensitive(False)
            self._pause_btn.set_sensitive(False)
        else:
            self._status_label.set_text(f"Pronto para gravar ({fmt})")
            self._record_btn.set_label("Gravar")
            self._record_btn.remove_css_class("destructive-action")
            self._record_btn.add_css_class("suggested-action")
            self._record_btn.set_sensitive(True)
            self._pause_btn.set_label("Pausar")
            self._pause_btn.set_sensitive(False)
