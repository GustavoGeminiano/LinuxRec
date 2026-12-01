"""Post-recording video duration probing and non-destructive trimming."""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

from linuxrec.media.encoders import FORMAT_PROFILES, select_codecs
from linuxrec.media.preflight import run_preflight


def _gst_quote(val: str) -> str:
    escaped = val.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def probe_duration_seconds(media_path: Path) -> float:
    """Query media duration in seconds using GStreamer."""
    Gst.init(None)
    pipe = Gst.parse_launch(f"filesrc location={_gst_quote(str(media_path))} ! decodebin ! fakesink")
    pipe.set_state(Gst.State.PAUSED)
    bus = pipe.get_bus()
    bus.timed_pop_filtered(4 * Gst.SECOND, Gst.MessageType.ASYNC_DONE | Gst.MessageType.ERROR)
    ok, dur_ns = pipe.query_duration(Gst.Format.TIME)
    pipe.set_state(Gst.State.NULL)
    if ok and dur_ns > 0:
        return dur_ns / float(Gst.SECOND)
    return 0.0


def build_trimmed_output_path(input_path: Path) -> Path:
    """Return `<stem>_cortado.<ext>` without overwriting existing files."""
    candidate = input_path.with_name(f"{input_path.stem}_cortado{input_path.suffix}")
    idx = 2
    while candidate.exists():
        candidate = input_path.with_name(f"{input_path.stem}_cortado_{idx}{input_path.suffix}")
        idx += 1
    return candidate


def trim_video(
    input_path: Path,
    start_s: float,
    end_s: float,
    *,
    output_path: Path | None = None,
) -> Path:
    """Trim `input_path` between `[start_s, end_s]` into a new file without modifying the original."""
    if end_s <= start_s:
        raise ValueError("O tempo final do corte deve ser maior que o inicial.")

    Gst.init(None)
    out = output_path or build_trimmed_output_path(input_path)
    fmt = input_path.suffix.lstrip(".").lower()
    if fmt not in FORMAT_PROFILES:
        fmt = "mp4"

    preflight = run_preflight()
    codecs = select_codecs(fmt, preflight)

    pipe = Gst.Pipeline.new("linuxrec-trimmer")
    src = Gst.ElementFactory.make("filesrc", "src")
    dec = Gst.ElementFactory.make("decodebin", "dec")
    vconv = Gst.ElementFactory.make("videoconvert", "vconv")
    venc = Gst.ElementFactory.make(codecs.video_encoder, "venc")
    mux = Gst.ElementFactory.make(codecs.profile.muxer, "mux")
    sink = Gst.ElementFactory.make("filesink", "sink")

    if not all((src, dec, vconv, venc, mux, sink)):
        raise RuntimeError("Falha ao criar pipeline de corte GStreamer.")

    src.set_property("location", str(input_path))
    sink.set_property("location", str(out))
    if codecs.profile.muxer in ("mp4mux", "qtmux") and mux.find_property("faststart") is not None:
        mux.set_property("faststart", True)

    for el in (src, dec, vconv, venc, mux, sink):
        pipe.add(el)
    src.link(dec)
    vconv.link(venc)
    venc.link(mux)
    mux.link(sink)

    aconv = Gst.ElementFactory.make("audioconvert", "aconv")
    aresamp = Gst.ElementFactory.make("audioresample", "aresamp")
    aenc = Gst.ElementFactory.make(codecs.audio_encoder, "aenc") if codecs.audio_encoder else None
    has_audio_chain = all((aconv, aresamp, aenc))
    if has_audio_chain:
        for el in (aconv, aresamp, aenc):
            pipe.add(el)
        aconv.link(aresamp)
        aresamp.link(aenc)
        aenc.link(mux)

    def _on_pad_added(_dec, pad: Gst.Pad) -> None:
        caps = pad.get_current_caps()
        name = caps.get_structure(0).get_name() if caps else ""
        if name.startswith("video/"):
            sink_pad = vconv.get_static_pad("sink")
            if sink_pad and not sink_pad.is_linked():
                pad.link(sink_pad)
        elif name.startswith("audio/") and has_audio_chain:
            sink_pad = aconv.get_static_pad("sink")
            if sink_pad and not sink_pad.is_linked():
                pad.link(sink_pad)

    dec.connect("pad-added", _on_pad_added)

    try:
        pipe.set_state(Gst.State.PAUSED)
        bus = pipe.get_bus()
        msg = bus.timed_pop_filtered(
            5 * Gst.SECOND, Gst.MessageType.ASYNC_DONE | Gst.MessageType.ERROR
        )
        if not msg or msg.type == Gst.MessageType.ERROR:
            raise RuntimeError("Falha ao abrir vídeo para corte.")

        start_ns = max(0, int(start_s * Gst.SECOND))
        end_ns = int(end_s * Gst.SECOND)
        ok = pipe.seek(
            1.0,
            Gst.Format.TIME,
            Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
            Gst.SeekType.SET,
            start_ns,
            Gst.SeekType.SET,
            end_ns,
        )
        if not ok:
            raise RuntimeError("Falha ao posicionar trecho de corte.")

        pipe.set_state(Gst.State.PLAYING)
        done = bus.timed_pop_filtered(
            120 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR
        )
        if not done or done.type != Gst.MessageType.EOS:
            raise RuntimeError("Erro ao exportar vídeo cortado.")
    finally:
        pipe.set_state(Gst.State.NULL)

    return out
