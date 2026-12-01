"""Async D-Bus client for org.freedesktop.portal.ScreenCast."""

from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass
from typing import Callable, Optional

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

logger = logging.getLogger(__name__)

PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SCREENCAST_IFACE = "org.freedesktop.portal.ScreenCast"
REQUEST_IFACE = "org.freedesktop.portal.Request"
SESSION_IFACE = "org.freedesktop.portal.Session"

SOURCE_MONITOR = 1
SOURCE_WINDOW = 2
CURSOR_HIDDEN = 1
CURSOR_EMBEDDED = 2


@dataclass
class ScreenCastStream:
    """Negotiated PipeWire stream info returned by ScreenCast portal."""

    node_id: int
    pipewire_fd: int
    width: int
    height: int
    session_handle: str
    restore_token: str = ""


class ScreenCastPortal:
    """Handles ScreenCast portal session creation, cursor negotiation, and Session::Closed."""

    def __init__(self) -> None:
        self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._session_handle: Optional[str] = None
        self._closed_sub_id: int = 0
        self._pipewire_fd: Optional[int] = None

    def query_capabilities(self) -> tuple[int, int, int]:
        """Return (AvailableSourceTypes, AvailableCursorModes, version)."""
        props = self._conn.call_sync(
            PORTAL_BUS,
            PORTAL_PATH,
            "org.freedesktop.DBus.Properties",
            "GetAll",
            GLib.Variant("(s)", (SCREENCAST_IFACE,)),
            GLib.VariantType("(a{sv})"),
            Gio.DBusCallFlags.NONE,
            3000,
            None,
        ).unpack()[0]
        return (
            int(props.get("AvailableSourceTypes", SOURCE_MONITOR)),
            int(props.get("AvailableCursorModes", CURSOR_EMBEDDED)),
            int(props.get("version", 1)),
        )

    def _call_portal_request(
        self,
        method: str,
        params: GLib.Variant,
        token: str,
        callback: Callable[[int, dict], None],
    ) -> None:
        sender = self._conn.get_unique_name().lstrip(":").replace(".", "_")
        req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        sub_id = 0

        def _on_response(_conn, _sender, _path, _iface, _sig, sig_params):
            nonlocal sub_id
            if sub_id:
                self._conn.signal_unsubscribe(sub_id)
                sub_id = 0
            code, results = sig_params.unpack()
            callback(code, results)

        sub_id = self._conn.signal_subscribe(
            PORTAL_BUS,
            REQUEST_IFACE,
            "Response",
            req_path,
            None,
            Gio.DBusSignalFlags.NONE,
            _on_response,
        )
        self._conn.call_sync(
            PORTAL_BUS,
            PORTAL_PATH,
            SCREENCAST_IFACE,
            method,
            params,
            GLib.VariantType("(o)"),
            Gio.DBusCallFlags.NONE,
            5000,
            None,
        )

    def start_screencast(
        self,
        *,
        source_types: int = SOURCE_MONITOR | SOURCE_WINDOW,
        show_cursor: bool = True,
        restore_token: str = "",
        on_ready: Callable[[ScreenCastStream], None],
        on_cancelled: Callable[[], None],
        on_error: Callable[[str], None],
        on_session_closed: Optional[Callable[[], None]] = None,
    ) -> None:
        """Run CreateSession -> SelectSources -> Start -> OpenPipeWireRemote asynchronously."""
        try:
            avail_sources, avail_cursors, version = self.query_capabilities()
        except Exception as exc:
            on_error(f"Portal ScreenCast indisponível: {exc}")
            return

        effective_sources = source_types & avail_sources or avail_sources
        cursor_mode = (
            CURSOR_EMBEDDED
            if (show_cursor and (avail_cursors & CURSOR_EMBEDDED))
            else CURSOR_HIDDEN
        )

        session_token = f"linuxrec_s_{secrets.token_hex(4)}"
        req_token = f"linuxrec_r_{secrets.token_hex(4)}"

        def _after_create(code: int, res: dict) -> None:
            if code != 0:
                on_cancelled() if code == 1 else on_error(f"CreateSession falhou ({code})")
                return
            self._session_handle = res["session_handle"]
            if on_session_closed:
                self._closed_sub_id = self._conn.signal_subscribe(
                    PORTAL_BUS,
                    SESSION_IFACE,
                    "Closed",
                    self._session_handle,
                    None,
                    Gio.DBusSignalFlags.NONE,
                    lambda *_: on_session_closed(),
                )

            sel_opts: dict[str, GLib.Variant] = {
                "handle_token": GLib.Variant("s", f"linuxrec_sel_{secrets.token_hex(4)}"),
                "types": GLib.Variant("u", effective_sources),
                "multiple": GLib.Variant("b", False),
                "cursor_mode": GLib.Variant("u", cursor_mode),
            }
            if version >= 4:
                sel_opts["persist_mode"] = GLib.Variant("u", 2)
                if restore_token:
                    sel_opts["restore_token"] = GLib.Variant("s", restore_token)

            self._call_portal_request(
                "SelectSources",
                GLib.Variant("(oa{sv})", (self._session_handle, sel_opts)),
                sel_opts["handle_token"].unpack(),
                _after_select,
            )

        def _after_select(code: int, _res: dict) -> None:
            if code != 0:
                on_cancelled() if code == 1 else on_error(f"SelectSources falhou ({code})")
                return
            start_token = f"linuxrec_st_{secrets.token_hex(4)}"
            self._call_portal_request(
                "Start",
                GLib.Variant(
                    "(osa{sv})",
                    (self._session_handle, "", {"handle_token": GLib.Variant("s", start_token)}),
                ),
                start_token,
                _after_start,
            )

        def _after_start(code: int, res: dict) -> None:
            if code != 0:
                on_cancelled() if code == 1 else on_error(f"Start falhou ({code})")
                return
            streams = res.get("streams", [])
            if not streams:
                on_error("Nenhum stream PipeWire retornado pelo portal.")
                return
            node_id, stream_props = streams[0]
            w, h = stream_props.get("size", (0, 0))
            new_token = res.get("restore_token", "")

            try:
                out_var, fd_list = self._conn.call_with_unix_fd_list_sync(
                    PORTAL_BUS,
                    PORTAL_PATH,
                    SCREENCAST_IFACE,
                    "OpenPipeWireRemote",
                    GLib.Variant("(oa{sv})", (self._session_handle, {})),
                    GLib.VariantType("(h)"),
                    Gio.DBusCallFlags.NONE,
                    5000,
                    None,
                    None,
                )
                fd_idx = out_var.unpack()[0]
                self._pipewire_fd = fd_list.get(fd_idx)
            except Exception as exc:
                on_error(f"OpenPipeWireRemote falhou: {exc}")
                return

            on_ready(
                ScreenCastStream(
                    node_id=int(node_id),
                    pipewire_fd=self._pipewire_fd,
                    width=int(w),
                    height=int(h),
                    session_handle=self._session_handle or "",
                    restore_token=str(new_token),
                )
            )

        self._call_portal_request(
            "CreateSession",
            GLib.Variant(
                "(a{sv})",
                (
                    {
                        "handle_token": GLib.Variant("s", req_token),
                        "session_handle_token": GLib.Variant("s", session_token),
                    },
                ),
            ),
            req_token,
            _after_create,
        )

    def close(self) -> None:
        """Close the portal session and PipeWire FD."""
        if self._closed_sub_id:
            self._conn.signal_unsubscribe(self._closed_sub_id)
            self._closed_sub_id = 0
        if self._session_handle:
            try:
                self._conn.call_sync(
                    PORTAL_BUS,
                    self._session_handle,
                    SESSION_IFACE,
                    "Close",
                    None,
                    None,
                    Gio.DBusCallFlags.NONE,
                    1000,
                    None,
                )
            except GLib.Error:
                pass
            self._session_handle = None
        if self._pipewire_fd is not None:
            try:
                os.close(self._pipewire_fd)
            except OSError:
                pass
            self._pipewire_fd = None
