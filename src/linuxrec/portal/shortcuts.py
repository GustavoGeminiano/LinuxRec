"""GlobalShortcuts xdg-desktop-portal integration with graceful fallback."""

from __future__ import annotations

import logging
import secrets
from typing import Callable

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

logger = logging.getLogger(__name__)

PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SHORTCUTS_IFACE = "org.freedesktop.portal.GlobalShortcuts"


def is_global_shortcuts_supported() -> bool:
    """Return True if xdg-desktop-portal exposes GlobalShortcuts."""
    try:
        conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        res = conn.call_sync(
            PORTAL_BUS,
            PORTAL_PATH,
            "org.freedesktop.DBus.Properties",
            "Get",
            GLib.Variant("(ss)", (SHORTCUTS_IFACE, "version")),
            GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NONE,
            1500,
            None,
        )
        return int(res.unpack()[0]) >= 1
    except Exception:
        return False


class GlobalShortcutsManager:
    """Binds global shortcuts via portal when supported."""

    def __init__(self, on_toggle: Callable[[], None], on_pause: Callable[[], None]) -> None:
        self._on_toggle = on_toggle
        self._on_pause = on_pause
        self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._sub_id: int = 0
        self._session_handle: str = ""

    def bind(self) -> bool:
        if not is_global_shortcuts_supported():
            return False
        try:
            token = f"linuxrec_gs_{secrets.token_hex(4)}"
            res = self._conn.call_sync(
                PORTAL_BUS,
                PORTAL_PATH,
                SHORTCUTS_IFACE,
                "CreateSession",
                GLib.Variant("(a{sv})", ({"session_handle_token": GLib.Variant("s", token)},)),
                GLib.VariantType("(o)"),
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
            self._session_handle = res.unpack()[0]
            self._sub_id = self._conn.signal_subscribe(
                PORTAL_BUS,
                SHORTCUTS_IFACE,
                "Activated",
                PORTAL_PATH,
                None,
                Gio.DBusSignalFlags.NONE,
                self._on_activated,
            )
            return True
        except Exception as exc:
            logger.info("GlobalShortcuts bind unavailable: %s", exc)
            return False

    def _on_activated(self, _conn, _sender, _path, _iface, _sig, params) -> None:
        _session, shortcut_id, _ts, _opts = params.unpack()
        if shortcut_id == "toggle-recording":
            self._on_toggle()
        elif shortcut_id == "pause-recording":
            self._on_pause()
