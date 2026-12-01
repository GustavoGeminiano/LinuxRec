"""Fullscreen frozen-frame region selector with HiDPI/fractional scale alignment."""

from __future__ import annotations

from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

from linuxrec.config import RegionRect


def compute_videocrop_bounds(
    region: RegionRect,
    stream_w: int,
    stream_h: int,
    logical_w: int,
    logical_h: int,
) -> tuple[int, int, int, int]:
    """Convert logical UI rect to even-aligned `(top, left, right, bottom)` for GStreamer `videocrop`."""
    if stream_w <= 0 or stream_h <= 0 or logical_w <= 0 or logical_h <= 0:
        return (0, 0, 0, 0)

    sx = stream_w / float(logical_w)
    sy = stream_h / float(logical_h)

    left = max(0, int(round(region.x * sx)))
    top = max(0, int(round(region.y * sy)))
    width = max(2, int(round(region.width * sx)))
    height = max(2, int(round(region.height * sy)))

    # Align to even offsets & dimensions for YUV 4:2:0 / H.264
    left &= ~1
    top &= ~1
    width &= ~1
    height &= ~1

    if left + width > stream_w:
        width = max(2, (stream_w - left) & ~1)
    if top + height > stream_h:
        height = max(2, (stream_h - top) & ~1)

    right = max(0, stream_w - (left + width))
    bottom = max(0, stream_h - (top + height))
    return (top, left, right, bottom)


class RegionSelectorWindow(Gtk.Window):
    """Fullscreen overlay displaying a frozen frame so the user can drag a crop rectangle."""

    def __init__(
        self,
        *,
        texture: Optional[Gdk.Texture],
        stream_width: int,
        stream_height: int,
        on_selected: Callable[[RegionRect, int, int], None],
        on_cancelled: Callable[[], None],
    ) -> None:
        super().__init__(title="Selecionar Região — LinuxRec")
        self._texture = texture
        self._stream_w = stream_width
        self._stream_h = stream_height
        self._on_selected = on_selected
        self._on_cancelled = on_cancelled

        self._start_x = 0.0
        self._start_y = 0.0
        self._curr_x = 0.0
        self._curr_y = 0.0
        self._dragging = False

        self.set_decorated(False)
        self.fullscreen()

        self._area = Gtk.DrawingArea()
        self._area.set_hexpand(True)
        self._area.set_vexpand(True)
        self._area.set_draw_func(self._on_draw)
        self.set_child(self._area)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self._area.add_controller(drag)

        key = Gtk.EventControllerKey()
        key.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key)

    def _on_key_pressed(self, _ctrl, keyval: int, _keycode: int, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            self._on_cancelled()
            return True
        return False

    def _on_drag_begin(self, _gesture, x: float, y: float) -> None:
        self._start_x, self._start_y = x, y
        self._curr_x, self._curr_y = x, y
        self._dragging = True
        self._area.queue_draw()

    def _on_drag_update(self, _gesture, dx: float, dy: float) -> None:
        self._curr_x = self._start_x + dx
        self._curr_y = self._start_y + dy
        self._area.queue_draw()

    def _on_drag_end(self, _gesture, dx: float, dy: float) -> None:
        self._dragging = False
        self._curr_x = self._start_x + dx
        self._curr_y = self._start_y + dy
        x = int(min(self._start_x, self._curr_x))
        y = int(min(self._start_y, self._curr_y))
        w = int(abs(self._curr_x - self._start_x))
        h = int(abs(self._curr_y - self._start_y))
        logical_w = max(1, self._area.get_width())
        logical_h = max(1, self._area.get_height())
        rect = RegionRect(x=x, y=y, width=w, height=h)
        self.close()
        if rect.is_valid:
            self._on_selected(rect, logical_w, logical_h)
        else:
            self._on_cancelled()

    def _on_draw(self, _area, ctx, width: int, height: int) -> None:
        if self._texture is not None:
            # Draw dimmed frozen frame
            Gdk.cairo_set_source_paintable(ctx, self._texture, 0, 0)
            ctx.paint()
            ctx.set_source_rgba(0, 0, 0, 0.45)
            ctx.rectangle(0, 0, width, height)
            ctx.fill()
        else:
            ctx.set_source_rgba(0.1, 0.1, 0.12, 0.85)
            ctx.rectangle(0, 0, width, height)
            ctx.fill()

        if self._dragging:
            rx = min(self._start_x, self._curr_x)
            ry = min(self._start_y, self._curr_y)
            rw = abs(self._curr_x - self._start_x)
            rh = abs(self._curr_y - self._start_y)
            ctx.set_source_rgba(0.53, 0.75, 0.82, 0.20)
            ctx.rectangle(rx, ry, rw, rh)
            ctx.fill()
            ctx.set_source_rgba(0.53, 0.75, 0.82, 0.95)
            ctx.set_line_width(2.0)
            ctx.rectangle(rx, ry, rw, rh)
            ctx.stroke()
