"""Pure Gio.DBusConnection StatusNotifierItem + com.canonical.dbusmenu server."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

from linuxrec.constants import APP_ID, APP_NAME
from linuxrec.core.controller import RecordingState

logger = logging.getLogger(__name__)

SNI_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <signal name="NewIcon"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
    <signal name="NewToolTip"/>
  </interface>
</node>
"""

DBUSMENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
  </interface>
</node>
"""

_MENU_IDS = {
    "toggle": 1,
    "pause": 2,
    "sep1": 3,
    "settings": 4,
    "quit": 5,
}


def _find_icon_theme_path() -> str:
    """Locate local icon directory when running from source checkout."""
    repo_icons = Path(__file__).resolve().parents[3] / "data" / "icons" / "hicolor" / "scalable" / "apps"
    if repo_icons.exists():
        return str(repo_icons)
    return ""


class StatusNotifierTray:
    """Manages SNI D-Bus registration, dynamic watcher detection, and menu actions."""

    def __init__(
        self,
        *,
        on_toggle: Callable[[], None],
        on_pause: Callable[[], None],
        on_settings: Callable[[], None],
        on_quit: Callable[[], None],
        on_watcher_changed: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self._on_toggle = on_toggle
        self._on_pause = on_pause
        self._on_settings = on_settings
        self._on_quit = on_quit
        self._on_watcher_changed = on_watcher_changed

        self._conn: Optional[Gio.DBusConnection] = None
        self._sni_reg_id: int = 0
        self._menu_reg_id: int = 0
        self._watch_id: int = 0
        self._watcher_available = False
        self._revision = 1
        self._state = RecordingState.IDLE
        self._tooltip_text = f"{APP_NAME} — Pronto para gravar"
        self._icon_theme_path = _find_icon_theme_path()

        self._sni_info = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        self._menu_info = Gio.DBusNodeInfo.new_for_xml(DBUSMENU_XML).interfaces[0]

    @property
    def watcher_available(self) -> bool:
        return self._watcher_available

    def start(self, connection: Optional[Gio.DBusConnection] = None) -> None:
        """Export D-Bus objects and start watching StatusNotifierWatcher."""
        self._conn = connection or Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._sni_reg_id = self._conn.register_object(
            SNI_PATH,
            self._sni_info,
            self._handle_sni_call,
            self._handle_sni_get_prop,
            None,
        )
        self._menu_reg_id = self._conn.register_object(
            MENU_PATH,
            self._menu_info,
            self._handle_menu_call,
            self._handle_menu_get_prop,
            None,
        )
        self._watch_id = Gio.bus_watch_name_on_connection(
            self._conn,
            WATCHER_NAME,
            Gio.BusNameWatcherFlags.NONE,
            self._on_watcher_appeared,
            self._on_watcher_vanished,
        )

    def stop(self) -> None:
        """Unregister D-Bus objects and watcher."""
        if self._watch_id:
            Gio.bus_unwatch_name(self._watch_id)
            self._watch_id = 0
        if self._conn:
            if self._sni_reg_id:
                self._conn.unregister_object(self._sni_reg_id)
                self._sni_reg_id = 0
            if self._menu_reg_id:
                self._conn.unregister_object(self._menu_reg_id)
                self._menu_reg_id = 0

    def update_state(self, state: RecordingState, tooltip: Optional[str] = None) -> None:
        """Update tray icon, status, and menu labels on recording state changes."""
        self._state = state
        if tooltip:
            self._tooltip_text = tooltip
        elif state == RecordingState.RECORDING:
            self._tooltip_text = f"{APP_NAME} — Gravando"
        elif state == RecordingState.PAUSED:
            self._tooltip_text = f"{APP_NAME} — Pausado"
        elif state == RecordingState.FINALIZING:
            self._tooltip_text = f"{APP_NAME} — Salvando vídeo..."
        else:
            self._tooltip_text = f"{APP_NAME} — Pronto para gravar"

        self._revision += 1
        if not self._conn:
            return

        status = "Active" if state in (RecordingState.RECORDING, RecordingState.PAUSED) else "Passive"
        for sig_name, variant in (
            ("NewIcon", None),
            ("NewStatus", GLib.Variant("(s)", (status,))),
            ("NewToolTip", None),
        ):
            self._conn.emit_signal(None, SNI_PATH, "org.kde.StatusNotifierItem", sig_name, variant)

        self._conn.emit_signal(
            None,
            MENU_PATH,
            "com.canonical.dbusmenu",
            "LayoutUpdated",
            GLib.Variant("(ui)", (self._revision, 0)),
        )

    def _icon_name(self) -> str:
        if self._state == RecordingState.RECORDING:
            return f"{APP_ID}-recording"
        if self._state == RecordingState.PAUSED:
            return f"{APP_ID}-paused"
        return APP_ID

    def _on_watcher_appeared(self, conn: Gio.DBusConnection, _name: str, _owner: str) -> None:
        self._watcher_available = True
        unique_name = conn.get_unique_name()
        try:
            conn.call_sync(
                WATCHER_NAME,
                WATCHER_PATH,
                WATCHER_NAME,
                "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (unique_name,)),
                None,
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            logger.info("Registered StatusNotifierItem with %s", WATCHER_NAME)
        except GLib.Error as exc:
            logger.warning("Failed to register SNI item: %s", exc)
        if self._on_watcher_changed:
            self._on_watcher_changed(True)

    def _on_watcher_vanished(self, _conn: Gio.DBusConnection, _name: str) -> None:
        self._watcher_available = False
        logger.info("StatusNotifierWatcher vanished; falling back to control window")
        if self._on_watcher_changed:
            self._on_watcher_changed(False)

    def _handle_sni_get_prop(
        self, _conn: Gio.DBusConnection, _sender: str, _path: str, _iface: str, prop: str
    ) -> GLib.Variant:
        if prop == "Category":
            return GLib.Variant("s", "ApplicationStatus")
        if prop == "Id":
            return GLib.Variant("s", APP_ID)
        if prop == "Title":
            return GLib.Variant("s", APP_NAME)
        if prop == "Status":
            active = self._state in (RecordingState.RECORDING, RecordingState.PAUSED)
            return GLib.Variant("s", "Active" if active else "Passive")
        if prop == "IconName":
            return GLib.Variant("s", self._icon_name())
        if prop == "IconThemePath":
            return GLib.Variant("s", self._icon_theme_path)
        if prop == "Menu":
            return GLib.Variant("o", MENU_PATH)
        if prop == "ItemIsMenu":
            return GLib.Variant("b", False)
        if prop == "ToolTip":
            return GLib.Variant("(sa(iiay)ss)", (self._icon_name(), [], APP_NAME, self._tooltip_text))
        return GLib.Variant("s", "")

    def _handle_sni_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        method: str,
        _params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method == "Activate":
            self._on_settings()
        elif method == "SecondaryActivate":
            self._on_toggle()
        invocation.return_value(None)

    def _menu_items(self) -> list[tuple[int, dict[str, GLib.Variant]]]:
        is_active = self._state in (RecordingState.RECORDING, RecordingState.PAUSED)
        toggle_label = "Parar Gravação" if is_active else "Iniciar Gravação"
        pause_label = "Retomar Gravação" if self._state == RecordingState.PAUSED else "Pausar Gravação"
        return [
            (
                _MENU_IDS["toggle"],
                {
                    "label": GLib.Variant("s", toggle_label),
                    "enabled": GLib.Variant("b", self._state != RecordingState.FINALIZING),
                },
            ),
            (
                _MENU_IDS["pause"],
                {
                    "label": GLib.Variant("s", pause_label),
                    "enabled": GLib.Variant("b", is_active),
                    "visible": GLib.Variant("b", is_active),
                },
            ),
            (_MENU_IDS["sep1"], {"type": GLib.Variant("s", "separator")}),
            (_MENU_IDS["settings"], {"label": GLib.Variant("s", "Configurações...")}),
            (_MENU_IDS["quit"], {"label": GLib.Variant("s", "Sair")}),
        ]

    def _handle_menu_get_prop(
        self, _conn: Gio.DBusConnection, _sender: str, _path: str, _iface: str, prop: str
    ) -> GLib.Variant:
        if prop == "Version":
            return GLib.Variant("u", 3)
        if prop == "TextDirection":
            return GLib.Variant("s", "ltr")
        if prop == "Status":
            return GLib.Variant("s", "normal")
        return GLib.Variant("s", "")

    def _handle_menu_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        method: str,
        params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method == "GetLayout":
            children = [
                GLib.Variant("(ia{sv}av)", (item_id, props, []))
                for item_id, props in self._menu_items()
            ]
            root = (0, {"children-display": GLib.Variant("s", "submenu")}, children)
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self._revision, root)))
            return

        if method == "GetGroupProperties":
            wanted = set(params.unpack()[0])
            items = [(item_id, props) for item_id, props in self._menu_items() if not wanted or item_id in wanted]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (items,)))
            return

        if method == "GetProperty":
            item_id, prop_name = params.unpack()
            for mid, props in self._menu_items():
                if mid == item_id and prop_name in props:
                    invocation.return_value(GLib.Variant("(v)", (props[prop_name],)))
                    return
            invocation.return_value(GLib.Variant("(v)", (GLib.Variant("s", ""),)))
            return

        if method == "Event":
            item_id, event_id, _data, _ts = params.unpack()
            if event_id == "clicked":
                if item_id == _MENU_IDS["toggle"]:
                    self._on_toggle()
                elif item_id == _MENU_IDS["pause"]:
                    self._on_pause()
                elif item_id == _MENU_IDS["settings"]:
                    self._on_settings()
                elif item_id == _MENU_IDS["quit"]:
                    self._on_quit()
            invocation.return_value(None)
            return

        invocation.return_value(None)
