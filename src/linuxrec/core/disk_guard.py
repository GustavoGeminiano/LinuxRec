"""Disk space guard for recording and two-stage faststart remux."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib

logger = logging.getLogger(__name__)

MIN_FREE_BYTES = 200 * 1024 * 1024  # 200 MiB safety floor


def has_enough_disk_space(target_dir: Path, required_bytes: int = MIN_FREE_BYTES) -> bool:
    """Return True if `target_dir` has at least `required_bytes` free."""
    target_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(target_dir)
    return usage.free >= required_bytes


def can_remux_safely(part_path: Path) -> bool:
    """Check if destination has enough space to remux `.part` without ENOSPC."""
    if not part_path.exists():
        return False
    size = part_path.stat().st_size
    return has_enough_disk_space(part_path.parent, required_bytes=size + 32 * 1024 * 1024)


class DiskGuard:
    """Polls disk space every 5 seconds during recording."""

    def __init__(self, target_dir: Path, on_low_disk: Callable[[], None]) -> None:
        self._target_dir = target_dir
        self._on_low_disk = on_low_disk
        self._source_id: Optional[int] = None

    def start(self) -> None:
        if self._source_id is None:
            self._source_id = GLib.timeout_add_seconds(5, self._check)

    def stop(self) -> None:
        if self._source_id is not None:
            GLib.source_remove(self._source_id)
            self._source_id = None

    def _check(self) -> bool:
        if not has_enough_disk_space(self._target_dir):
            logger.warning("Low disk space in %s; triggering safe stop", self._target_dir)
            self._source_id = None
            self._on_low_disk()
            return False
        return True
