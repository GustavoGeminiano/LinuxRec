"""Webcam source resolution: Flatpak Camera portal with v4l2src host fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
gi.require_version("Gst", "1.0")
from gi.repository import Gio, GLib, Gst


def is_flatpak() -> bool:
    return Path("/.flatpak-info").exists()


def open_camera_portal_fd() -> Optional[int]:
    """Request PipeWire camera FD from org.freedesktop.portal.Camera inside Flatpak."""
    try:
        conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        out_var, fd_list = conn.call_with_unix_fd_list_sync(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Camera",
            "OpenPipeWireRemote",
            GLib.Variant("(a{sv})", ({},)),
            GLib.VariantType("(h)"),
            Gio.DBusCallFlags.NONE,
            3000,
            None,
            None,
        )
        return fd_list.get(out_var.unpack()[0])
    except Exception:
        return None


def make_webcam_element(device: str = "auto", *, use_test_source: bool = False) -> Optional[Gst.Element]:
    """Create a GStreamer webcam source element (test, Camera portal, or v4l2src)."""
    if use_test_source:
        src = Gst.ElementFactory.make("videotestsrc", "camsrc")
        if src:
            src.set_property("is-live", True)
            src.set_property("pattern", "ball")
        return src

    if is_flatpak():
        fd = open_camera_portal_fd()
        if fd is not None:
            pw = Gst.ElementFactory.make("pipewiresrc", "camsrc")
            if pw:
                pw.set_property("fd", fd)
                pw.set_property("do-timestamp", True)
                return pw

    v4l2 = Gst.ElementFactory.make("v4l2src", "camsrc")
    if v4l2 and device and device != "auto":
        v4l2.set_property("device", device)
    return v4l2
