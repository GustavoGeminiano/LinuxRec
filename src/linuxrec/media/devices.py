"""Unified Gst.DeviceMonitor discovery for audio and video devices."""

from __future__ import annotations

from dataclasses import dataclass

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst


@dataclass(frozen=True)
class MediaDevice:
    """Represents an audio source, audio monitor, or webcam device."""

    device_id: str
    display_name: str
    media_class: str
    is_monitor: bool = False


def list_devices(media_class: str) -> list[MediaDevice]:
    """Enumerate devices for `Audio/Source`, `Audio/Sink`, or `Video/Source`."""
    Gst.init(None)
    monitor = Gst.DeviceMonitor.new()
    monitor.add_filter(media_class, None)
    devices: list[MediaDevice] = []
    if not monitor.start():
        return devices
    try:
        for dev in monitor.get_devices():
            props = dev.get_properties()
            name = dev.get_display_name()
            dev_class = dev.get_device_class()
            dev_id = ""
            if props:
                dev_id = (
                    props.get_string("node.name")
                    or props.get_string("device.api")
                    or props.get_string("api.v4l2.path")
                    or name
                )
            is_mon = False
            if props and props.get_string("device.class") == "monitor":
                is_mon = True
            elif ".monitor" in dev_id:
                is_mon = True
            devices.append(
                MediaDevice(
                    device_id=dev_id or name,
                    display_name=name,
                    media_class=dev_class,
                    is_monitor=is_mon,
                )
            )
    finally:
        monitor.stop()
    return devices


def is_default_sink_headphones() -> bool:
    """Best-effort check whether the active audio output is headphones/headset."""
    sinks = list_devices("Audio/Sink")
    for sink in sinks:
        lower = f"{sink.display_name} {sink.device_id}".lower()
        if any(k in lower for k in ("headphone", "headset", "earphone", "airpods", "buds")):
            return True
    return False
