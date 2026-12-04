"""Library of finished videos: scanning, metadata cache, thumbnails, rename/delete."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .media import (IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, MediaError, grab_frame, is_image, probe,
                    thumbnail_time)
from .paths import Tools, app_data_dir


@dataclass
class Entry:
    path: str
    name: str
    size: int
    mtime: float
    width: int = 0
    height: int = 0
    duration: float = 0.0
    fps: float = 0.0
    vcodec: str = ""
    thumb: str = ""
    # Extra info recorded when the app created the file.
    source: str = ""
    style: str = ""
    target: str = ""
    created: float = 0.0
    probed: bool = False
    kind: str = "video"      # "video" | "image"
    fmt: str = ""

    @property
    def date(self) -> float:
        return self.created or self.mtime


class Library:
    """Lists every video in the output folder plus anything the app produced elsewhere."""

    def __init__(self, tools: Tools, data_dir: Path | None = None):
        self.tools = tools
        self.data_dir = data_dir or app_data_dir()
        self.index_path = self.data_dir / "library.json"
        self.thumb_dir = self.data_dir / "thumbs"
        self.thumb_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._index: dict[str, dict] = {}
        self._load()

    # ---- persistence ---------------------------------------------------- #
    def _load(self) -> None:
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._index = raw
        except (OSError, ValueError):
            self._index = {}

    def _save(self) -> None:
        with self._lock:
            try:
                tmp = self.index_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self._index, indent=1), encoding="utf-8")
                tmp.replace(self.index_path)
            except OSError:
                pass

    @staticmethod
    def _key(path: Path | str) -> str:
        return os.path.normcase(os.path.abspath(str(path)))

    # ---- api ------------------------------------------------------------ #
    def register(self, path: Path, *, source: str = "", style: str = "", target: str = "") -> None:
        """Remember a file the app has just produced (so it shows even outside the folder)."""
        with self._lock:
            rec = self._index.setdefault(self._key(path), {})
            rec.update({"path": str(path), "source": source, "style": style,
                        "target": target, "created": time.time(), "managed": True})
            self._save()

    def scan(self, folder: Path) -> list[Entry]:
        """Fast listing (no probing). Missing metadata is filled by `enrich`."""
        found: dict[str, Path] = {}
        if folder.is_dir():
            for p in folder.iterdir():
                if p.is_file() and p.suffix.lower() in (VIDEO_EXTENSIONS | IMAGE_EXTENSIONS) \
                        and not p.name.startswith("."):
                    found[self._key(p)] = p
        with self._lock:
            for key, rec in list(self._index.items()):
                if rec.get("managed") and key not in found:
                    p = Path(rec.get("path", ""))
                    if p.is_file():
                        found[key] = p
            entries = []
            for key, p in found.items():
                try:
                    st = p.stat()
                except OSError:
                    continue
                rec = self._index.get(key, {})
                e = Entry(path=str(p), name=p.name, size=st.st_size, mtime=st.st_mtime,
                          source=rec.get("source", ""), style=rec.get("style", ""),
                          target=rec.get("target", ""), created=rec.get("created", 0.0),
                          kind="image" if is_image(p) else "video")
                meta = rec.get("meta")
                if meta and meta.get("size") == st.st_size and abs(meta.get("mtime", 0) - st.st_mtime) < 1:
                    e.width, e.height = meta.get("width", 0), meta.get("height", 0)
                    e.duration, e.fps = meta.get("duration", 0.0), meta.get("fps", 0.0)
                    e.vcodec = meta.get("vcodec", "")
                    e.fmt = meta.get("fmt", "")
                    thumb = meta.get("thumb", "")
                    if thumb and Path(thumb).is_file():
                        e.thumb = thumb
                        e.probed = True
                entries.append(e)
        return entries

    def enrich(self, e: Entry) -> Entry:
        """Read size/duration and build the thumbnail (slow; call off the UI thread)."""
        p = Path(e.path)
        digest = hashlib.sha1(f"{self._key(p)}|{e.size}|{e.mtime}".encode()).hexdigest()[:20]
        thumb = self.thumb_dir / f"{digest}.jpg"
        if e.kind == "image":
            self._enrich_image(e, p, thumb)
        else:
            try:
                info = probe(self.tools.ffprobe, p)
                e.width, e.height, e.duration = info.width, info.height, info.duration
                e.fps, e.vcodec = info.fps_float, info.vcodec
            except MediaError:
                pass
            if not thumb.is_file():
                grab_frame(self.tools.ffmpeg, p, thumbnail_time(e.duration), thumb, max_width=480)
        e.thumb = str(thumb) if thumb.is_file() else ""
        e.probed = True
        with self._lock:
            rec = self._index.setdefault(self._key(p), {"path": str(p)})
            rec["meta"] = {"size": e.size, "mtime": e.mtime, "width": e.width, "height": e.height,
                           "duration": e.duration, "fps": e.fps, "vcodec": e.vcodec,
                           "fmt": e.fmt, "thumb": e.thumb}
            self._save()
        return e

    @staticmethod
    def _enrich_image(e: Entry, p: Path, thumb: Path) -> None:
        from PIL import Image, ImageOps
        Image.MAX_IMAGE_PIXELS = None
        try:
            with Image.open(p) as im:
                e.fmt = im.format or p.suffix.lstrip(".").upper()
                im.draft("RGB", (960, 960))          # fast JPEG decode at reduced size
                im = ImageOps.exif_transpose(im)
                e.width, e.height = im.size
                if not thumb.is_file():
                    im.thumbnail((480, 480), Image.LANCZOS)
                    if im.mode in ("RGBA", "LA", "P"):
                        im = im.convert("RGBA")
                        bg = Image.new("RGB", im.size, (40, 42, 50))
                        bg.paste(im, mask=im.getchannel("A"))
                        im = bg
                    im.convert("RGB").save(thumb, "JPEG", quality=85)
            # draft() may have reduced the size: read the real one.
            with Image.open(p) as im:
                w, h = im.size
                if (im.getexif() or {}).get(0x0112, 1) in (5, 6, 7, 8):
                    w, h = h, w
                e.width, e.height = w, h
        except Exception:  # noqa: BLE001 - unreadable picture: list it without details
            pass

    def rename(self, e: Entry, new_name: str) -> Path:
        new_name = new_name.strip()
        bad = set('\\/:*?"<>|')
        if not new_name or any(c in bad for c in new_name) or new_name in (".", ".."):
            raise ValueError('A file name can\'t be empty or contain any of \\ / : * ? " < > |')
        old = Path(e.path)
        if not Path(new_name).suffix:
            new_name += old.suffix
        new = old.with_name(new_name)
        if self._key(new) == self._key(old):
            if new.name != old.name:   # case-only change on Windows
                tmp = old.with_name(old.name + ".renaming")
                old.rename(tmp)
                tmp.rename(new)
            return new
        if new.exists():
            raise FileExistsError(f'"{new.name}" already exists in this folder.')
        old.rename(new)
        with self._lock:
            rec = self._index.pop(self._key(old), None)
            if rec is not None:
                rec["path"] = str(new)
                if "meta" in rec:
                    rec["meta"]["mtime"] = new.stat().st_mtime
                self._index[self._key(new)] = rec
            self._save()
        return new

    def forget(self, path: Path | str) -> None:
        with self._lock:
            rec = self._index.pop(self._key(path), None)
            self._save()
        thumb = (rec or {}).get("meta", {}).get("thumb")
        if thumb:
            try:
                Path(thumb).unlink()
            except OSError:
                pass
