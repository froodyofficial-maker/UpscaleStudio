"""Locations of bundled tools, per-user data and default folders."""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from . import APP_ID

IS_WINDOWS = os.name == "nt"
EXE_SUFFIX = ".exe" if IS_WINDOWS else ""

# Prefix used for every temporary working folder, so stale ones can be found
# and removed after a crash or power loss.
TEMP_PREFIX = "upscalestudio_job_"


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    override = os.environ.get("UPSCALE_STUDIO_TOOLS")
    if override:
        roots.append(Path(override))
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        roots.append(exe_dir / "tools")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass) / "tools")
    # Running from source: <repo>/tools
    roots.append(Path(__file__).resolve().parent.parent / "tools")
    return roots


@dataclass
class Tools:
    ffmpeg: Path | None
    ffprobe: Path | None
    realesrgan: Path | None
    models_dir: Path | None

    @property
    def missing(self) -> list[str]:
        out = []
        if not self.ffmpeg:
            out.append("ffmpeg" + EXE_SUFFIX)
        if not self.ffprobe:
            out.append("ffprobe" + EXE_SUFFIX)
        if not self.realesrgan:
            out.append("realesrgan-ncnn-vulkan" + EXE_SUFFIX)
        if not self.models_dir:
            out.append("realesrgan models")
        return out

    @property
    def ok(self) -> bool:
        return not self.missing


def find_tools() -> Tools:
    ffmpeg = ffprobe = resr = models = None
    for root in _candidate_roots():
        if not root.is_dir():
            continue
        for sub in (root / "ffmpeg", root / "ffmpeg" / "bin", root):
            if ffmpeg is None and (sub / f"ffmpeg{EXE_SUFFIX}").is_file():
                ffmpeg = sub / f"ffmpeg{EXE_SUFFIX}"
            if ffprobe is None and (sub / f"ffprobe{EXE_SUFFIX}").is_file():
                ffprobe = sub / f"ffprobe{EXE_SUFFIX}"
        for sub in (root / "realesrgan", root):
            exe = sub / f"realesrgan-ncnn-vulkan{EXE_SUFFIX}"
            if resr is None and exe.is_file():
                resr = exe
                if (sub / "models").is_dir():
                    models = sub / "models"
    # Fall back to PATH for FFmpeg when running from source.
    if ffmpeg is None and shutil.which("ffmpeg"):
        ffmpeg = Path(shutil.which("ffmpeg"))
    if ffprobe is None and shutil.which("ffprobe"):
        ffprobe = Path(shutil.which("ffprobe"))
    return Tools(ffmpeg, ffprobe, resr, models)


def app_data_dir() -> Path:
    if IS_WINDOWS:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = base / APP_ID
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_output_dir() -> Path:
    return Path.home() / "Videos" / "Upscaled"


def default_work_dir() -> Path:
    if IS_WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / APP_ID / "work"
    return app_data_dir() / "work"
