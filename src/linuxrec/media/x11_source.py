"""X11/Xorg capture fallback using ximagesrc when ScreenCast portal is unavailable."""

from __future__ import annotations

import os

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst


def is_x11_session() -> bool:
    """Return True when running under X11/Xorg."""
    return os.environ.get("XDG_SESSION_TYPE", "").lower() == "x11"


def can_use_x11_fallback() -> bool:
    """Return True if X11 session is active and GStreamer ximagesrc is installed."""
    Gst.init(None)
    return is_x11_session() and Gst.ElementFactory.find("ximagesrc") is not None
