"""Encoder cascade and output container format profiles."""

from __future__ import annotations

from dataclasses import dataclass

from linuxrec.media.preflight import PreflightResult


@dataclass(frozen=True)
class FormatProfile:
    """Container and codec configuration for a given output format."""

    fmt: str
    extension: str
    muxer: str
    video_candidates: tuple[str, ...]
    audio_candidates: tuple[str, ...]
    needs_faststart_remux: bool


FORMAT_PROFILES: dict[str, FormatProfile] = {
    "mp4": FormatProfile(
        fmt="mp4",
        extension=".mp4",
        muxer="mp4mux",
        video_candidates=("vah264enc", "vaapih264enc", "nvh264enc", "x264enc", "openh264enc"),
        audio_candidates=("avenc_aac", "fdkaacenc", "faac"),
        needs_faststart_remux=True,
    ),
    "mkv": FormatProfile(
        fmt="mkv",
        extension=".mkv",
        muxer="matroskamux",
        video_candidates=("vah264enc", "vaapih264enc", "nvh264enc", "x264enc", "openh264enc"),
        audio_candidates=("opusenc", "avenc_aac", "fdkaacenc", "faac"),
        needs_faststart_remux=False,
    ),
    "webm": FormatProfile(
        fmt="webm",
        extension=".webm",
        muxer="webmmux",
        video_candidates=("vp9enc", "vp8enc"),
        audio_candidates=("opusenc",),
        needs_faststart_remux=False,
    ),
    "mov": FormatProfile(
        fmt="mov",
        extension=".mov",
        muxer="qtmux",
        video_candidates=("vah264enc", "vaapih264enc", "nvh264enc", "x264enc", "openh264enc"),
        audio_candidates=("avenc_aac", "fdkaacenc", "faac"),
        needs_faststart_remux=True,
    ),
}


@dataclass(frozen=True)
class SelectedCodecs:
    """Resolved GStreamer encoder elements for a recording."""

    profile: FormatProfile
    video_encoder: str
    audio_encoder: str


def select_codecs(
    output_format: str,
    preflight: PreflightResult,
    *,
    hardware_accel: str = "auto",
) -> SelectedCodecs:
    """Choose the best working video and audio encoders for the requested format."""
    profile = FORMAT_PROFILES.get(output_format, FORMAT_PROFILES["mp4"])

    candidates = profile.video_candidates
    if hardware_accel == "cpu":
        candidates = tuple(c for c in candidates if not c.startswith(("va", "nv")))

    video_enc = next((c for c in candidates if c in preflight.working_video_encoders), "")
    if not video_enc:
        raise RuntimeError(
            f"Nenhum encoder de vídeo compatível encontrado para {profile.fmt.upper()}."
        )

    audio_enc = next(
        (c for c in profile.audio_candidates if c in preflight.working_audio_encoders),
        "",
    )
    return SelectedCodecs(profile=profile, video_encoder=video_enc, audio_encoder=audio_enc)


def configure_video_encoder_props(encoder_name: str, quality: str, fps: int) -> dict[str, object]:
    """Return GStreamer property dict tuned for short GOP (fast trim/crash-safety)."""
    gop = max(30, fps * 2)  # 2-second keyframe interval
    if encoder_name == "x264enc":
        crf = {"high": 18, "medium": 23, "compact": 28}.get(quality, 20)
        return {
            "tune": "zerolatency",
            "speed-preset": "veryfast",
            "pass": "qual",
            "quantizer": crf,
            "key-int-max": gop,
        }
    if encoder_name == "openh264enc":
        bitrate = {"high": 8_000_000, "medium": 4_500_000, "compact": 2_000_000}.get(quality, 5_000_000)
        return {"bitrate": bitrate, "gop-size": gop}
    if encoder_name in ("vah264enc", "vaapih264enc", "nvh264enc"):
        return {"key-int-max": gop} if encoder_name == "vaapih264enc" else {}
    if encoder_name in ("vp9enc", "vp8enc"):
        return {"deadline": 1, "cpu-used": 4}
    return {}
