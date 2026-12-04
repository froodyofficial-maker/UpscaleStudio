"""Picture upscaling: one or many images through Real-ESRGAN.

For each picture:
    open with Pillow (fix EXIF rotation, keep transparency) -> lossless PNG
    -> Real-ESRGAN on the GPU -> Lanczos to the exact target size
    -> save as PNG / JPEG / WebP with the original colour profile and EXIF.
Temporary files live in one job folder that is always removed. Sources are only read.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

from .engine import (STYLES, Callbacks, Cancelled, EngineError, Plan, Progress, _resr_error,
                     _unique_path, default_output_name, make_plan_dims)
from .media import popen_kwargs
from .paths import TEMP_PREFIX, Tools

# Our own (and the user's) files: no "decompression bomb" limit, but stay sane.
Image.MAX_IMAGE_PIXELS = None
MAX_OUTPUT_PIXELS = 400_000_000

IMAGE_TARGETS = {"2x": "2×", "3x": "3×", "4x": "4×", "1080p": "1080p", "1440p": "1440p", "4K": "4K"}
IMAGE_FORMATS = {
    "png": ("PNG (lossless)", ".png"),
    "jpg": ("JPEG (quality 95)", ".jpg"),
    "webp": ("WebP (quality 95)", ".webp"),
}
PCT = re.compile(r"(\d+(?:\.\d+)?)%")


@dataclass
class ImageJobConfig:
    sources: list[Path]
    output_dir: Path
    target: str = "4x"
    style: str = "live"
    fmt: str = "png"
    gpu_id: int = 0
    tta: bool = False
    tile: int = 0
    work_dir: Path | None = None


@dataclass
class ImageResult:
    source: Path
    output: Path
    plan: Plan


@dataclass
class ImageBatchResult:
    items: list[ImageResult]
    failures: list[tuple[Path, str]] = field(default_factory=list)
    seconds: float = 0.0
    kind: str = "image"


def describe_image(path: Path) -> tuple[int, int, str, bool]:
    """(width, height, format, has_alpha) with EXIF rotation applied."""
    with Image.open(path) as im:
        w, h = im.size
        try:
            if im.getexif().get(0x0112, 1) in (5, 6, 7, 8):
                w, h = h, w
        except Exception:  # noqa: BLE001
            pass
        return w, h, im.format or path.suffix.lstrip(".").upper(), _has_alpha(im)


def _has_alpha(im: Image.Image) -> bool:
    return im.mode in ("RGBA", "LA", "PA", "RGBa", "La") or \
        (im.mode == "P" and "transparency" in im.info)


class ImageJob:
    def __init__(self, cfg: ImageJobConfig, tools: Tools, callbacks: Callbacks | None = None):
        if not tools.ok:
            raise EngineError("Missing tools: " + ", ".join(tools.missing))
        self.cfg, self.tools = cfg, tools
        self.cb = callbacks or Callbacks()
        self._stop = threading.Event()
        self._user_cancel = False
        self._proc: subprocess.Popen | None = None

    def cancel(self) -> None:
        self._user_cancel = True
        self._stop.set()
        p = self._proc
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass

    @property
    def cancelled(self) -> bool:
        return self._user_cancel

    def _check(self):
        if self._stop.is_set():
            raise Cancelled()

    def run(self) -> ImageBatchResult:
        cfg = self.cfg
        work_root = Path(cfg.work_dir or tempfile.gettempdir())
        work_root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=work_root))
        t0 = time.monotonic()
        res = ImageBatchResult(items=[])
        n = len(cfg.sources)
        try:
            cfg.output_dir.mkdir(parents=True, exist_ok=True)
            for i, src in enumerate(cfg.sources):
                self._check()
                try:
                    item = self._one(Path(src), tmp, i, n, t0)
                    res.items.append(item)
                    self.cb.frame(str(item.output))
                except Cancelled:
                    raise
                except Exception as e:  # noqa: BLE001 - keep going with the rest
                    if self._stop.is_set():
                        raise Cancelled() from e
                    msg = str(e) or e.__class__.__name__
                    self.cb.log(f"FAILED {src}: {msg}")
                    res.failures.append((Path(src), msg))
                finally:
                    for f in tmp.iterdir():
                        try:
                            f.unlink()
                        except OSError:
                            pass
            res.seconds = time.monotonic() - t0
            if not res.items:
                raise EngineError("No picture could be upscaled.\n\n" +
                                  "\n".join(f"{p.name}: {m.splitlines()[0]}" for p, m in res.failures))
            self.cb.progress(Progress("Done", n, n, elapsed=res.seconds, kind="image",
                                      message=f"{len(res.items)} of {n} pictures"))
            return res
        finally:
            self.cancel_proc_only()
            shutil.rmtree(tmp, ignore_errors=True)

    def cancel_proc_only(self):
        p = self._proc
        if p is not None and p.poll() is None:
            p.kill()
            p.wait(timeout=10)

    def _emit(self, i: int, n: int, frac: float, t0: float, name: str):
        el = time.monotonic() - t0
        done = i + frac
        eta = (el / done) * (n - done) if done > 0.05 else None
        self.cb.progress(Progress(f"Upscaling picture {i + 1} of {n}", int(done * 100), n * 100,
                                  eta=eta, elapsed=el, message=name, kind="image"))

    def _one(self, src: Path, tmp: Path, i: int, n: int, t0: float) -> ImageResult:
        cfg, tools = self.cfg, self.tools
        style = STYLES[cfg.style]
        self._emit(i, n, 0.0, t0, src.name)
        with Image.open(src) as raw:
            icc = raw.info.get("icc_profile")
            try:
                exif = raw.getexif()
            except Exception:  # noqa: BLE001
                exif = None
            im = ImageOps.exif_transpose(raw)
            alpha = _has_alpha(im)
            im = im.convert("RGBA" if alpha else "RGB")
        w, h = im.size
        plan = make_plan_dims(w, h, cfg.target, style, even=False)
        if plan.upscaled_w * plan.upscaled_h > MAX_OUTPUT_PIXELS or \
                plan.out_w * plan.out_h > MAX_OUTPUT_PIXELS:
            raise EngineError(f"{w}×{h} is too large to upscale ×{plan.model_scale} "
                              f"(result would be over {MAX_OUTPUT_PIXELS // 1_000_000} megapixels). "
                              "Choose a smaller size.")
        self.cb.log(f"{src.name}: {plan.describe}  model={style.model}")
        inp, outp = tmp / f"in_{i}.png", tmp / f"out_{i}.png"
        im.save(inp, compress_level=1)
        del im

        cmd = [tools.realesrgan, "-i", inp, "-o", outp, "-n", style.model,
               "-s", str(plan.model_scale), "-m", tools.models_dir, "-g", str(cfg.gpu_id),
               "-t", str(cfg.tile), "-f", "png"]
        if cfg.tta:
            cmd.append("-x")
        self._check()
        self.cb.log("$ " + " ".join(str(c) for c in cmd))
        self._proc = subprocess.Popen([str(c) for c in cmd], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                      **popen_kwargs())
        tail: list[str] = []
        for raw_line in iter(self._proc.stderr.readline, b""):
            line = raw_line.decode("utf-8", "replace").strip()
            m = PCT.fullmatch(line)
            if m:
                self._emit(i, n, min(0.95, float(m.group(1)) / 100 * 0.95), t0, src.name)
            elif line:
                tail = (tail + [line])[-40:]
        self._proc.wait()
        self._check()
        if self._proc.returncode != 0 or not outp.is_file():
            raise EngineError(_resr_error(tail, self._proc.returncode, int(outp.is_file()), 1))

        with Image.open(outp) as up:
            up.load()
            if up.size != (plan.out_w, plan.out_h):
                up = up.resize((plan.out_w, plan.out_h), Image.LANCZOS)
            label, ext = IMAGE_FORMATS.get(cfg.fmt, IMAGE_FORMATS["png"])
            save_kw: dict = {}
            if icc:
                save_kw["icc_profile"] = icc
            if exif is not None and len(exif):
                exif[0x0112] = 1          # pixels are already upright
                save_kw["exif"] = exif.tobytes()
            final_tmp = tmp / f"final_{i}{ext}"
            if cfg.fmt == "jpg":
                if up.mode == "RGBA":
                    bg = Image.new("RGB", up.size, (255, 255, 255))
                    bg.paste(up, mask=up.getchannel("A"))
                    up = bg
                up.convert("RGB").save(final_tmp, "JPEG", quality=95, subsampling=0,
                                       optimize=True, **save_kw)
            elif cfg.fmt == "webp":
                up.save(final_tmp, "WEBP", quality=95, method=4, **save_kw)
            else:
                up.save(final_tmp, "PNG", compress_level=6, **save_kw)
        out = _unique_path(cfg.output_dir / default_output_name(src, cfg.target, cfg.style, ext))
        shutil.move(str(final_tmp), str(out))
        self._emit(i, n, 1.0, t0, src.name)
        self.cb.log(f"Saved {out}")
        return ImageResult(src, out, plan)

