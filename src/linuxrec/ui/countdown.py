"""Visible countdown window that closes cleanly before video capture starts."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GLib", "2.0")
from gi.repository import Adw, GLib, Gtk


class CountdownWindow(Adw.Window):
    """Centered countdown overlay (`3, 2, 1`) dismissed prior to starting GStreamer."""

    def __init__(
        self,
        seconds: int,
        *,
        on_done: Callable[[], None],
        on_cancel: Callable[[], None],
    ) -> None:
        super().__init__(title="Iniciando gravação")
        self._remaining = max(1, seconds)
        self._on_done = on_done
        self._on_cancel = on_cancel
        self._timer_id: int = 0
        self._cancelled = False

        self.set_default_size(260, 180)
        self.set_resizable(False)
        self.set_deletable(False)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(20)
        box.set_margin_bottom(20)
        box.set_margin_start(24)
        box.set_margin_end(24)
        box.set_valign(Gtk.Align.CENTER)

        title = Gtk.Label(label="Gravando em...")
        title.add_css_class("dim-label")
        box.append(title)

        self._num_label = Gtk.Label(label=str(self._remaining))
        self._num_label.add_css_class("title-1")
        box.append(self._num_label)

        cancel_btn = Gtk.Button(label="Cancelar")
        cancel_btn.add_css_class("pill")
        cancel_btn.connect("clicked", lambda *_: self.cancel())
        box.append(cancel_btn)

        self.set_content(box)

    def start(self) -> None:
        self.present()
        self._timer_id = GLib.timeout_add_seconds(1, self._tick)

    def _tick(self) -> bool:
        if self._cancelled:
            return False
        self._remaining -= 1
        if self._remaining <= 0:
            self._timer_id = 0
            self.close()
            # Small delay so compositor unmaps the countdown window before first frame
            GLib.timeout_add(150, lambda: (self._on_done(), False)[1])
            return False
        self._num_label.set_text(str(self._remaining))
        return True

    def cancel(self) -> None:
        if self._cancelled:
            return
        self._cancelled = True
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        self.close()
        self._on_cancel()
