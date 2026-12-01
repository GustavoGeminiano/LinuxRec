"""Tests for StatusNotifierItem D-Bus registration and dbusmenu."""

import threading
import unittest

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

from linuxrec.core.controller import RecordingState
from linuxrec.tray.sni import MENU_PATH, SNI_PATH, StatusNotifierTray


class TestStatusNotifierTray(unittest.TestCase):
    def test_sni_export_and_menu_actions(self) -> None:
        events: list[str] = []
        tray = StatusNotifierTray(
            on_toggle=lambda: events.append("toggle"),
            on_pause=lambda: events.append("pause"),
            on_settings=lambda: events.append("settings"),
            on_quit=lambda: events.append("quit"),
        )
        conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        tray.start(connection=conn)
        loop = GLib.MainLoop()
        results: dict[str, object] = {}

        def _client() -> None:
            try:
                client = Gio.DBusConnection.new_for_address_sync(
                    Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None),
                    Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                    | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
                    None,
                    None,
                )
                unique = conn.get_unique_name()
                res1 = client.call_sync(
                    unique,
                    SNI_PATH,
                    "org.freedesktop.DBus.Properties",
                    "Get",
                    GLib.Variant("(ss)", ("org.kde.StatusNotifierItem", "IconName")),
                    GLib.VariantType("(v)"),
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                )
                results["icon1"] = res1.unpack()[0]

                tray.update_state(RecordingState.RECORDING)
                res2 = client.call_sync(
                    unique,
                    SNI_PATH,
                    "org.freedesktop.DBus.Properties",
                    "Get",
                    GLib.Variant("(ss)", ("org.kde.StatusNotifierItem", "IconName")),
                    GLib.VariantType("(v)"),
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                )
                results["icon2"] = res2.unpack()[0]

                client.call_sync(
                    unique,
                    MENU_PATH,
                    "com.canonical.dbusmenu",
                    "Event",
                    GLib.Variant("(isvu)", (4, "clicked", GLib.Variant("s", ""), 0)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                )
            except Exception as exc:
                results["error"] = exc
            finally:
                GLib.idle_add(loop.quit)

        t = threading.Thread(target=_client, daemon=True)
        t.start()
        try:
            loop.run()
            t.join(timeout=2)
            self.assertNotIn("error", results)
            self.assertEqual(results["icon1"], "io.github.linuxrec.LinuxRec")
            self.assertEqual(results["icon2"], "io.github.linuxrec.LinuxRec-recording")
            self.assertEqual(events, ["settings"])
        finally:
            tray.stop()
