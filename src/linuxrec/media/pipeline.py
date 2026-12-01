"""GStreamer recording pipeline with crash-safe .part recording and two-stage remux."""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GLib", "2.0")
from gi.repository import GLib, Gst

from linuxrec.config import AppConfig, RegionRect
from linuxrec.core.disk_guard import can_remux_safely
from linuxrec.media.encoders import SelectedCodecs, configure_video_encoder_props
from linuxrec.portal.camera import make_webcam_element
from linuxrec.ui.region_selector import compute_videocrop_bounds

logger = logging.getLogger(__name__)


@dataclass
class VideoSourceSpec:
    """Describes the video input source for the recording pipeline."""

    kind: str  # "pipewire" | "x11" | "test"
    pipewire_fd: int = -1
    pipewire_node_id: int = 0
    x11_display: str = ""
    test_width: int = 1280
    test_height: int = 720
    stream_width: int = 0
    stream_height: int = 0
    logical_width: int = 0
    logical_height: int = 0
    region: Optional[RegionRect] = None


def generate_output_path(output_dir: Path, extension: str) -> Path:
    """Create a timestamped output file path inside `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return output_dir / f"LinuxRec_{stamp}{extension}"


def find_orphan_parts(output_dir: Path) -> list[Path]:
    """Return unfinalized `.part` recordings left behind by a crash."""
    if not output_dir.exists():
        return []
    return sorted(p for p in output_dir.glob("LinuxRec_*.part") if p.is_file() and p.stat().st_size > 0)


def remux_to_faststart(part_path: Path, final_path: Path, muxer_name: str = "mp4mux") -> Path:
    """Two-stage remux: `.part` -> `.remux.tmp` (faststart) -> atomic `os.replace`."""
    Gst.init(None)
    remux_tmp = final_path.with_name(f".{final_path.name}.remux.tmp")
    if remux_tmp.exists():
        remux_tmp.unlink()

    # Probe whether part_path has an audio stream by trying qtdemux with parsebin/decode-free remux
    has_audio = _probe_has_audio(part_path)
    v_parse = " ! h264parse" if Gst.ElementFactory.find("h264parse") else ""
    a_parse = " ! aacparse" if Gst.ElementFactory.find("aacparse") else ""
    if has_audio:
        desc = (
            f"filesrc location={_gst_quote(str(part_path))} ! qtdemux name=d "
            f"{muxer_name} name=m faststart=true ! filesink location={_gst_quote(str(remux_tmp))} "
            f"d.video_0 ! queue{v_parse} ! m.video_0 "
            f"d.audio_0 ! queue{a_parse} ! m.audio_0"
        )
    else:
        desc = (
            f"filesrc location={_gst_quote(str(part_path))} ! qtdemux name=d "
            f"{muxer_name} name=m faststart=true ! filesink location={_gst_quote(str(remux_tmp))} "
            f"d.video_0 ! queue{v_parse} ! m.video_0"
        )

    pipe = Gst.parse_launch(desc)
    try:
        pipe.set_state(Gst.State.PLAYING)
        bus = pipe.get_bus()
        msg = bus.timed_pop_filtered(
            120 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR
        )
        if not msg or msg.type != Gst.MessageType.EOS:
            err = msg.parse_error()[0].message if msg and msg.type == Gst.MessageType.ERROR else "timeout"
            raise RuntimeError(f"Remux falhou: {err}")
    finally:
        pipe.set_state(Gst.State.NULL)

    if not remux_tmp.exists() or remux_tmp.stat().st_size == 0:
        raise RuntimeError("Arquivo remuxado vazio.")

    os.replace(remux_tmp, final_path)
    part_path.unlink(missing_ok=True)
    return final_path


def _probe_has_audio(media_path: Path) -> bool:
    """Quickly inspect container pads to see if an audio stream is present."""
    pipe = Gst.parse_launch(f"filesrc location={_gst_quote(str(media_path))} ! qtdemux name=d")
    demux = pipe.get_by_name("d")
    found_audio = False

    def _on_pad(_elem, pad):
        nonlocal found_audio
        if pad.get_name().startswith("audio"):
            found_audio = True

    demux.connect("pad-added", _on_pad)
    pipe.set_state(Gst.State.PAUSED)
    bus = pipe.get_bus()
    bus.timed_pop_filtered(2 * Gst.SECOND, Gst.MessageType.ASYNC_DONE | Gst.MessageType.ERROR)
    pipe.set_state(Gst.State.NULL)
    return found_audio


def _gst_quote(val: str) -> str:
    escaped = val.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def compute_pip_geometry(
    stream_w: int,
    stream_h: int,
    corner: str,
    size: str,
    margin: int = 24,
) -> tuple[int, int, int, int]:
    """Compute `(xpos, ypos, width, height)` for the webcam PiP overlay."""
    scale = {"small": 0.15, "medium": 0.22, "large": 0.30}.get(size, 0.22)
    pip_w = max(64, int(round(stream_w * scale)) & ~1)
    pip_h = max(48, int(round(pip_w * 9 / 16)) & ~1)
    if "left" in corner:
        xpos = margin
    else:
        xpos = max(0, stream_w - pip_w - margin)
    if "top" in corner:
        ypos = margin
    else:
        ypos = max(0, stream_h - pip_h - margin)
    return (xpos, ypos, pip_w, pip_h)


class RecordingPipeline:
    """Manages a live GStreamer recording pipeline with `.part` crash-safety and pause support."""

    def __init__(
        self,
        config: AppConfig,
        codecs: SelectedCodecs,
        source: VideoSourceSpec,
        *,
        include_audio_test: bool = False,
        include_webcam_test: bool = False,
        on_eos: Optional[Callable[[Path], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        Gst.init(None)
        self.config = config
        self.codecs = codecs
        self.source = source
        self.include_audio_test = include_audio_test
        self.include_webcam_test = include_webcam_test
        self._on_eos = on_eos
        self._on_error = on_error

        self.final_path = generate_output_path(
            Path(config.output_dir), codecs.profile.extension
        )
        self.part_path = self.final_path.with_name(f".{self.final_path.name}.part")

        self._pipeline: Optional[Gst.Pipeline] = None
        self._video_valve: Optional[Gst.Element] = None
        self._audio_valve: Optional[Gst.Element] = None
        self._video_enc_pad: Optional[Gst.Pad] = None
        self._audio_enc_pad: Optional[Gst.Pad] = None
        self._pause_started_ns: Optional[int] = None
        self._total_paused_ns: int = 0
        self._bus_watch_id: int = 0
        self._stopped = False
        self._eos_event = threading.Event()

    def build_and_start(self) -> None:
        """Construct the GStreamer pipeline and transition to PLAYING."""
        pipe = Gst.Pipeline.new("linuxrec-pipeline")
        mux = Gst.ElementFactory.make(self.codecs.profile.muxer, "mux")
        sink = Gst.ElementFactory.make("filesink", "sink")
        if not mux or not sink:
            raise RuntimeError(f"Falha ao criar muxer {self.codecs.profile.muxer} ou filesink.")

        sink.set_property("location", str(self.part_path))
        if self.codecs.profile.muxer in ("mp4mux", "qtmux"):
            # Fragmented MP4 during capture for crash resilience
            mux.set_property("fragment-duration", 1000)
            if mux.find_property("streamable") is not None:
                mux.set_property("streamable", True)

        pipe.add(mux)
        pipe.add(sink)
        mux.link(sink)

        self._build_video_branch(pipe, mux)
        if self.include_audio_test or (
            self.codecs.audio_encoder and (self.config.record_mic or self.config.record_system_audio)
        ):
            self._build_audio_branch(pipe, mux)

        bus = pipe.get_bus()
        bus.add_signal_watch()
        self._bus_watch_id = bus.connect("message", self._on_bus_message)

        self._pipeline = pipe
        ret = pipe.set_state(Gst.State.PLAYING)
        if ret == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError("Não foi possível iniciar o pipeline de gravação GStreamer.")

    def _build_video_branch(self, pipe: Gst.Pipeline, mux: Gst.Element) -> None:
        src = self._make_video_source()
        convert = Gst.ElementFactory.make("videoconvert", "vconv")
        rate = Gst.ElementFactory.make("videorate", "vrate")
        caps_fps = Gst.ElementFactory.make("capsfilter", "vcaps")
        valve = Gst.ElementFactory.make("valve", "vvalve")
        queue = Gst.ElementFactory.make("queue", "vqueue")
        enc = Gst.ElementFactory.make(self.codecs.video_encoder, "venc")
        if not all((src, convert, rate, caps_fps, valve, queue, enc)):
            raise RuntimeError("Falha ao criar elementos do ramo de vídeo.")

        caps_fps.set_property(
            "caps",
            Gst.Caps.from_string(f"video/x-raw,framerate={self.config.fps}/1"),
        )
        for prop_k, prop_v in configure_video_encoder_props(
            self.codecs.video_encoder, self.config.quality, self.config.fps
        ).items():
            if enc.find_property(prop_k) is not None:
                enc.set_property(prop_k, prop_v)

        elements = [src]
        if self.source.region and self.source.region.is_valid:
            crop = Gst.ElementFactory.make("videocrop", "vcrop")
            if crop:
                sw = self.source.stream_width or self.source.test_width
                sh = self.source.stream_height or self.source.test_height
                lw = self.source.logical_width or sw
                lh = self.source.logical_height or sh
                top, left, right, bottom = compute_videocrop_bounds(
                    self.source.region, sw, sh, lw, lh
                )
                crop.set_property("top", top)
                crop.set_property("left", left)
                crop.set_property("right", right)
                crop.set_property("bottom", bottom)
                elements.append(crop)

        elements.extend([convert, rate, caps_fps])

        use_pip = self.config.webcam_enabled or self.include_webcam_test
        if use_pip:
            comp = Gst.ElementFactory.make("compositor", "vcomp")
            cam_src = make_webcam_element(
                self.config.webcam_device, use_test_source=self.include_webcam_test
            )
            if comp and cam_src:
                for el in elements:
                    pipe.add(el)
                for a, b in zip(elements, elements[1:]):
                    a.link(b)
                pipe.add(comp)
                elements[-1].link(comp)

                sw = self.source.stream_width or self.source.test_width or 1280
                sh = self.source.stream_height or self.source.test_height or 720
                xpos, ypos, pip_w, pip_h = compute_pip_geometry(
                    sw, sh, self.config.webcam_corner, self.config.webcam_size
                )
                cam_conv = Gst.ElementFactory.make("videoconvert", "camconv")
                cam_scale = Gst.ElementFactory.make("videoscale", "camscale")
                cam_caps = Gst.ElementFactory.make("capsfilter", "camcaps")
                cam_caps.set_property(
                    "caps",
                    Gst.Caps.from_string(f"video/x-raw,width={pip_w},height={pip_h}"),
                )
                cam_chain = [cam_src, cam_conv, cam_scale, cam_caps]
                if self.config.webcam_mirror:
                    flip = Gst.ElementFactory.make("videoflip", "camflip")
                    if flip:
                        flip.set_property("method", "horizontal-flip")
                        cam_chain.insert(2, flip)
                for cel in cam_chain:
                    pipe.add(cel)
                for a, b in zip(cam_chain, cam_chain[1:]):
                    a.link(b)
                cam_pad = comp.get_request_pad("sink_%u")
                cam_chain[-1].get_static_pad("src").link(cam_pad)
                cam_pad.set_property("xpos", xpos)
                cam_pad.set_property("ypos", ypos)

                tail = [comp, valve, queue, enc]
                for el in (valve, queue, enc):
                    pipe.add(el)
                for a, b in zip(tail, tail[1:]):
                    a.link(b)
            else:
                use_pip = False

        if not use_pip:
            elements.extend([valve, queue, enc])
            for el in elements:
                pipe.add(el)
            for a, b in zip(elements, elements[1:]):
                if not a.link(b):
                    raise RuntimeError(f"Falha ao linkar {a.get_name()} -> {b.get_name()}")

        # Link encoder (with parser for H.264 if available) to muxer
        if self.codecs.profile.fmt in ("mp4", "mov", "mkv") and "264" in self.codecs.video_encoder:
            parser = Gst.ElementFactory.make("h264parse", "vparse")
            if parser:
                pipe.add(parser)
                enc.link(parser)
                parser.link(mux)
            else:
                enc.link(mux)
        else:
            enc.link(mux)

        self._video_valve = valve
        self._video_enc_pad = enc.get_static_pad("sink")

    def _make_video_source(self) -> Gst.Element:
        if self.source.kind == "pipewire":
            src = Gst.ElementFactory.make("pipewiresrc", "vsrc")
            if not src:
                raise RuntimeError("Elemento pipewiresrc ausente.")
            src.set_property("fd", self.source.pipewire_fd)
            src.set_property("path", str(self.source.pipewire_node_id))
            src.set_property("do-timestamp", True)
            if src.find_property("keepalive-time") is not None:
                src.set_property("keepalive-time", 33)
            return src

        if self.source.kind == "x11":
            src = Gst.ElementFactory.make("ximagesrc", "vsrc")
            if not src:
                raise RuntimeError("Elemento ximagesrc ausente.")
            src.set_property("use-damage", False)
            src.set_property("show-pointer", self.config.show_cursor)
            return src

        src = Gst.ElementFactory.make("videotestsrc", "vsrc")
        src.set_property("is-live", True)
        return src

    def _build_audio_branch(self, pipe: Gst.Pipeline, mux: Gst.Element) -> None:
        if not self.codecs.audio_encoder:
            return
        mixer = Gst.ElementFactory.make("audiomixer", "amixer")
        conv = Gst.ElementFactory.make("audioconvert", "aconv")
        resamp = Gst.ElementFactory.make("audioresample", "aresamp")
        valve = Gst.ElementFactory.make("valve", "avalve")
        queue = Gst.ElementFactory.make("queue", "aqueue")
        enc = Gst.ElementFactory.make(self.codecs.audio_encoder, "aenc")
        if not all((mixer, conv, resamp, valve, queue, enc)):
            return

        if self.include_audio_test:
            asrc = Gst.ElementFactory.make("audiotestsrc", "asrc_test")
            asrc.set_property("is-live", True)
            pipe.add(asrc)
            pipe.add(mixer)
            asrc.link(mixer)
        else:
            added_any = False
            pipe.add(mixer)
            if self.config.record_system_audio:
                sys_src = Gst.ElementFactory.make("pulsesrc", "asrc_sys")
                if sys_src:
                    if self.config.system_audio_device:
                        sys_src.set_property("device", self.config.system_audio_device)
                    pipe.add(sys_src)
                    sys_src.link(mixer)
                    added_any = True
            if self.config.record_mic:
                mic_src = Gst.ElementFactory.make("pulsesrc", "asrc_mic")
                if mic_src:
                    if self.config.mic_device and self.config.mic_device != "default":
                        mic_src.set_property("device", self.config.mic_device)
                    pipe.add(mic_src)
                    mic_src.link(mixer)
                    added_any = True
            if not added_any:
                pipe.remove(mixer)
                return

        for el in (conv, resamp, valve, queue, enc):
            pipe.add(el)
        mixer.link(conv)
        conv.link(resamp)
        resamp.link(valve)
        valve.link(queue)
        queue.link(enc)
        enc.link(mux)

        self._audio_valve = valve
        self._audio_enc_pad = enc.get_static_pad("sink")

    def set_paused(self, paused: bool) -> None:
        """Pause or resume recording using valve + running-time pad offset."""
        if not self._pipeline:
            return
        clock = self._pipeline.get_clock()
        now = clock.get_time() if clock else 0

        if paused and self._pause_started_ns is None:
            self._pause_started_ns = now
            if self._video_valve:
                self._video_valve.set_property("drop", True)
            if self._audio_valve:
                self._audio_valve.set_property("drop", True)
        elif not paused and self._pause_started_ns is not None:
            paused_delta = max(0, now - self._pause_started_ns)
            self._total_paused_ns += paused_delta
            self._pause_started_ns = None
            offset = -self._total_paused_ns
            if self._video_enc_pad:
                self._video_enc_pad.set_offset(offset)
            if self._audio_enc_pad:
                self._audio_enc_pad.set_offset(offset)
            if self._video_valve:
                self._video_valve.set_property("drop", False)
            if self._audio_valve:
                self._audio_valve.set_property("drop", False)

    def stop(self, timeout_s: float = 2.0, on_before_null: Optional[Callable[[], None]] = None) -> Path:
        """Send EOS to all sources, drain pipeline, and finalize `.part` into the final output file."""
        if self._stopped:
            return self.final_path
        self._stopped = True

        # Ensure valves are open so EOS flows through
        if self._pause_started_ns is not None:
            self.set_paused(False)

        if self._pipeline:
            logger.info("Sending EOS to live sources...")
            sent_any = False
            for src_name in ("vsrc", "camsrc", "asrc_sys", "asrc_mic", "asrc_test"):
                elem = self._pipeline.get_by_name(src_name)
                if elem is not None:
                    elem.send_event(Gst.Event.new_eos())
                    sent_any = True
            if not sent_any:
                self._pipeline.send_event(Gst.Event.new_eos())

            got_eos = self._eos_event.wait(timeout=timeout_s)
            logger.info("EOS wait finished (got_eos=%s); tearing down pipeline", got_eos)

            pipe = self._pipeline
            self._pipeline = None

            if on_before_null:
                on_before_null()

            # Remove bus watch and set NULL on main thread if a main loop is running,
            # or directly if called from a standalone/headless test without a main loop.
            done_null = threading.Event()

            def _teardown() -> bool:
                try:
                    bus = pipe.get_bus()
                    if self._bus_watch_id:
                        bus.disconnect(self._bus_watch_id)
                        self._bus_watch_id = 0
                    bus.remove_signal_watch()
                    pipe.set_state(Gst.State.NULL)
                finally:
                    done_null.set()
                return False

            if GLib.main_depth() > 0 or threading.current_thread() is not threading.main_thread():
                GLib.idle_add(_teardown)
                if not done_null.wait(timeout=3.0):
                    logger.warning("Main-thread teardown timed out; forcing NULL directly")
                    pipe.set_state(Gst.State.NULL)
            else:
                _teardown()

        logger.info("Finalizing recording file: %s", self.final_path)
        return self._finalize_file()

    def _finalize_file(self) -> Path:
        if not self.part_path.exists():
            raise RuntimeError("Arquivo temporário de gravação não encontrado.")

        if self.codecs.profile.needs_faststart_remux and can_remux_safely(self.part_path):
            try:
                return remux_to_faststart(
                    self.part_path, self.final_path, self.codecs.profile.muxer
                )
            except Exception as exc:
                logger.warning("Faststart remux failed (%s); keeping fragmented file.", exc)

        os.replace(self.part_path, self.final_path)
        return self.final_path

    def _on_bus_message(self, _bus: Gst.Bus, msg: Gst.Message) -> None:
        if msg.type == Gst.MessageType.EOS:
            self._eos_event.set()
            if self._on_eos and not self._stopped:
                GLib.idle_add(self._handle_external_eos)
        elif msg.type == Gst.MessageType.ERROR:
            err, _dbg = msg.parse_error()
            logger.error("GStreamer error: %s", err.message)
            self._eos_event.set()
            if self._on_error:
                GLib.idle_add(self._on_error, err.message)

    def _handle_external_eos(self) -> bool:
        try:
            final = self.stop()
            if self._on_eos:
                self._on_eos(final)
        except Exception as exc:
            if self._on_error:
                self._on_error(str(exc))
        return False
