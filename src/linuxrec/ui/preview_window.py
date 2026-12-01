"""Post-recording preview and dual-handle timeline trim window."""

from __future__ import annotations

import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from linuxrec.media.trimmer import probe_duration_seconds, trim_video


class TrimTimeline(Gtk.DrawingArea):
    """Single timeline bar with draggable In/Out handles."""

    def __init__(self, duration_s: float, on_changed) -> None:
        super().__init__()
        self.duration_s = max(0.1, duration_s)
        self.in_s = 0.0
        self.out_s = self.duration_s
        self._on_changed = on_changed
        self._active_handle: str | None = None

        self.set_size_request(-1, 44)
        self.set_draw_func(self._on_draw)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", lambda *_: setattr(self, "_active_handle", None))
        self.add_controller(drag)

    def _x_to_sec(self, x: float) -> float:
        w = max(1, self.get_width() - 24)
        frac = max(0.0, min(1.0, (x - 12.0) / w))
        return frac * self.duration_s

    def _on_drag_begin(self, _g, x: float, _y: float) -> None:
        t = self._x_to_sec(x)
        self._active_handle = "in" if abs(t - self.in_s) <= abs(t - self.out_s) else "out"

    def _on_drag_update(self, gesture, dx: float, _dy: float) -> None:
        ok, sx, _sy = gesture.get_start_point()
        if not ok:
            return
        t = self._x_to_sec(sx + dx)
        if self._active_handle == "in":
            self.in_s = max(0.0, min(t, self.out_s - 0.2))
        elif self._active_handle == "out":
            self.out_s = min(self.duration_s, max(t, self.in_s + 0.2))
        self.queue_draw()
        self._on_changed(self.in_s, self.out_s)

    def _on_draw(self, _area, ctx, width: int, height: int) -> None:
        bar_w = max(1, width - 24)
        y_mid = height / 2.0
        ctx.set_source_rgba(0.3, 0.3, 0.35, 0.9)
        ctx.rectangle(12, y_mid - 4, bar_w, 8)
        ctx.fill()

        x1 = 12 + (self.in_s / self.duration_s) * bar_w
        x2 = 12 + (self.out_s / self.duration_s) * bar_w
        ctx.set_source_rgba(0.2, 0.65, 0.95, 0.9)
        ctx.rectangle(x1, y_mid - 4, max(2, x2 - x1), 8)
        ctx.fill()

        for hx in (x1, x2):
            ctx.set_source_rgba(0.95, 0.95, 0.98, 1.0)
            ctx.arc(hx, y_mid, 8, 0, 6.28318)
            ctx.fill()


class PreviewWindow(Adw.ApplicationWindow):
    """Player + non-destructive Trim UI for finished recordings."""

    def __init__(self, app: Adw.Application, video_path: Path) -> None:
        super().__init__(application=app, title=f"Preview — {video_path.name}")
        self._video_path = video_path
        self._duration_s = max(0.5, probe_duration_seconds(video_path))
        self.set_default_size(760, 520)

        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        folder_btn = Gtk.Button(label="Abrir pasta")
        folder_btn.connect("clicked", lambda *_: self._open_folder())
        header.pack_end(folder_btn)
        view.add_top_bar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        self._video = Gtk.Video.new_for_file(Gio.File.new_for_path(str(video_path)))
        self._video.set_vexpand(True)
        self._video.set_autoplay(True)
        box.append(self._video)

        self._range_label = Gtk.Label()
        box.append(self._range_label)

        self._timeline = TrimTimeline(self._duration_s, self._on_range_changed)
        box.append(self._timeline)
        self._on_range_changed(0.0, self._duration_s)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_halign(Gtk.Align.END)
        self._trim_btn = Gtk.Button(label="Cortar (Salvar cópia)")
        self._trim_btn.add_css_class("suggested-action")
        self._trim_btn.connect("clicked", lambda *_: self._export_trim())
        actions.append(self._trim_btn)
        box.append(actions)

        view.set_content(box)
        self.set_content(view)

        key = Gtk.EventControllerKey()
        key.connect("key-pressed", self._on_key)
        self.add_controller(key)

    def _on_range_changed(self, start_s: float, end_s: float) -> None:
        dur = max(0.0, end_s - start_s)
        self._range_label.set_text(
            f"Início: {start_s:.1f}s  |  Fim: {end_s:.1f}s  |  Duração final: {dur:.1f}s  (Teclas I/O/Espaço)"
        )

    def _on_key(self, _ctrl, keyval: int, _kc: int, _st) -> bool:
        stream = self._video.get_media_stream()
        if keyval == Gdk.KEY_space and stream:
            stream.pause() if stream.get_playing() else stream.play()
            return True
        if keyval in (Gdk.KEY_i, Gdk.KEY_I) and stream:
            pos = stream.get_timestamp() / 1_000_000.0
            self._timeline.in_s = max(0.0, min(pos, self._timeline.out_s - 0.2))
            self._timeline.queue_draw()
            self._on_range_changed(self._timeline.in_s, self._timeline.out_s)
            return True
        if keyval in (Gdk.KEY_o, Gdk.KEY_O) and stream:
            pos = stream.get_timestamp() / 1_000_000.0
            self._timeline.out_s = min(self._duration_s, max(pos, self._timeline.in_s + 0.2))
            self._timeline.queue_draw()
            self._on_range_changed(self._timeline.in_s, self._timeline.out_s)
            return True
        return False

    def _open_folder(self) -> None:
        Gio.AppInfo.launch_default_for_uri(self._video_path.parent.as_uri(), None)

    def _export_trim(self) -> None:
        self._trim_btn.set_sensitive(False)
        self._trim_btn.set_label("Exportando...")
        start_s, end_s = self._timeline.in_s, self._timeline.out_s

        def _worker() -> None:
            try:
                out = trim_video(self._video_path, start_s, end_s)
                GLib.idle_add(self._on_trim_done, str(out), None)
            except Exception as exc:
                GLib.idle_add(self._on_trim_done, "", str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_trim_done(self, out_path: str, error: str | None) -> bool:
        self._trim_btn.set_sensitive(True)
        self._trim_btn.set_label("Cortar (Salvar cópia)")
        if error:
            self._range_label.set_text(f"Erro ao cortar: {error}")
        else:
            self._range_label.set_text(f"Salvo em: {Path(out_path).name}")
        return False
