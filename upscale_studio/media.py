"""FFmpeg / FFprobe helpers: probing, thumbnails, single-frame grabs."""
from __future__ import annotations

import json
import math
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .paths import IS_WINDOWS

VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".flv",
    ".mpg", ".mpeg", ".ts", ".m2ts", ".mts", ".3gp", ".ogv", ".vob",
}


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".jfif"}


def is_image(path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTENSIONS


class MediaError(RuntimeError):
    pass


def popen_kwargs() -> dict:
    """Keep child processes from flashing console windows on Windows."""
    if not IS_WINDOWS:
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": si}


def run(cmd: list, timeout: float | None = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(c) for c in cmd],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        **popen_kwargs(),
    )


def _fraction(text: str | None) -> Fraction | None:
    if not text or text in ("0/0", "N/A"):
        return None
    try:
        f = Fraction(text)
    except (ValueError, ZeroDivisionError):
        return None
    return f if f > 0 else None


@dataclass
class VideoInfo:
    path: Path
    width: int            # displayed width (after rotation), in pixels
    height: int           # displayed height (after rotation), in pixels
    sar: Fraction         # sample aspect ratio
    fps: Fraction
    duration: float
    frames: int
    vcodec: str
    pix_fmt: str
    color_space: str | None
    field_order: str | None
    rotation: int
    has_audio: bool
    audio_codecs: list[str]
    size_bytes: int
    bit_rate: int | None

    @property
    def fps_float(self) -> float:
        return float(self.fps)

    @property
    def fps_str(self) -> str:
        return f"{self.fps.numerator}/{self.fps.denominator}"

    @property
    def display_width(self) -> float:
        return self.width * float(self.sar)

    @property
    def interlaced(self) -> bool:
        return (self.field_order or "") in ("tt", "bb", "tb", "bt")

    @property
    def resolution_label(self) -> str:
        return resolution_label(self.width, self.height)


def resolution_label(w: int, h: int) -> str:
    short = min(w, h)
    for limit, name in ((4320, "8K"), (2160, "4K"), (1440, "1440p"), (1080, "1080p"),
                        (720, "720p"), (576, "576p"), (480, "480p"), (360, "360p")):
        if short >= limit * 0.97:
            return name
    return f"{short}p"


def probe(ffprobe: Path, path: Path) -> VideoInfo:
    path = Path(path)
    if not path.is_file():
        raise MediaError(f"File not found: {path}")
    try:
        res = run([ffprobe, "-v", "error", "-print_format", "json",
                   "-show_format", "-show_streams", str(path)], timeout=60)
    except subprocess.TimeoutExpired as e:
        raise MediaError("Timed out while reading the video file.") from e
    if res.returncode != 0:
        msg = res.stderr.decode("utf-8", "replace").strip().splitlines()
        raise MediaError("Could not read this file as a video.\n" + (msg[-1] if msg else ""))
    data = json.loads(res.stdout.decode("utf-8", "replace") or "{}")
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise MediaError("This file has no video stream.")
    audio = [s for s in streams if s.get("codec_type") == "audio"]

    w, h = int(video.get("width") or 0), int(video.get("height") or 0)
    if w <= 0 or h <= 0:
        raise MediaError("Could not determine the video resolution.")

    rotation = 0
    tags = video.get("tags") or {}
    if "rotate" in tags:
        try:
            rotation = int(float(tags["rotate"]))
        except ValueError:
            pass
    for sd in video.get("side_data_list") or []:
        if "rotation" in sd:
            try:
                rotation = int(float(sd["rotation"]))
            except (TypeError, ValueError):
                pass
    rotation %= 360
    if rotation in (90, 270):
        w, h = h, w

    sar = _fraction(video.get("sample_aspect_ratio", "1:1").replace(":", "/")) or Fraction(1)
    if rotation in (90, 270):
        sar = 1 / sar

    fps = _fraction(video.get("avg_frame_rate")) or _fraction(video.get("r_frame_rate")) or Fraction(30)
    if fps > 240:  # bogus timebase-derived values
        fps = _fraction(video.get("r_frame_rate")) or Fraction(30)
        if fps > 240:
            fps = Fraction(30)

    duration = 0.0
    for src in (fmt.get("duration"), video.get("duration")):
        try:
            duration = float(src)
            if duration > 0:
                break
        except (TypeError, ValueError):
            continue
    frames = 0
    try:
        frames = int(video.get("nb_frames") or 0)
    except ValueError:
        frames = 0
    if duration > 0:
        frames = max(1, int(round(duration * float(fps))))
    elif frames > 0:
        duration = frames / float(fps)

    try:
        bit_rate = int(fmt.get("bit_rate")) if fmt.get("bit_rate") else None
    except ValueError:
        bit_rate = None

    return VideoInfo(
        path=path,
        width=w,
        height=h,
        sar=sar,
        fps=fps,
        duration=duration,
        frames=frames,
        vcodec=video.get("codec_name", "?"),
        pix_fmt=video.get("pix_fmt", "?"),
        color_space=video.get("color_space"),
        field_order=video.get("field_order"),
        rotation=rotation,
        has_audio=bool(audio),
        audio_codecs=[a.get("codec_name", "?") for a in audio],
        size_bytes=path.stat().st_size,
        bit_rate=bit_rate,
    )


def grab_frame(ffmpeg: Path, src: Path, at: float, dst: Path, max_width: int | None = None,
               timeout: float = 60) -> bool:
    """Save one frame of *src* at *at* seconds as an image. Returns True on success."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    vf = []
    if max_width:
        vf.append(f"scale='min({max_width},iw)':-2")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
           "-ss", f"{max(0.0, at):.3f}", "-i", str(src), "-frames:v", "1"]
    if vf:
        cmd += ["-vf", ",".join(vf)]
    if dst.suffix.lower() in (".jpg", ".jpeg"):
        cmd += ["-q:v", "3"]
    cmd.append(str(dst))
    try:
        res = run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    if res.returncode == 0 and dst.is_file() and dst.stat().st_size > 0:
        return True
    # Seeking past the last keyframe of short clips can yield nothing: retry at 0.
    if at > 0:
        return grab_frame(ffmpeg, src, 0.0, dst, max_width, timeout)
    return False


def thumbnail_time(duration: float) -> float:
    if duration <= 0:
        return 0.0
    return min(duration * 0.15, max(0.0, duration - 0.5))


def fmt_duration(seconds: float) -> str:
    if not seconds or seconds < 0 or math.isnan(seconds):
        return "0:00"
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(n: int | float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
