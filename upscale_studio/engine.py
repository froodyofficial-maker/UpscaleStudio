"""The upscaling pipeline.

    FFmpeg decode ──raw RGB──▶ PNG batches ──▶ Real-ESRGAN (GPU, Vulkan)
         ──▶ upscaled PNGs ──pipe──▶ FFmpeg encode (Lanczos to exact target)
         ──▶ mux with the ORIGINAL audio (stream copy) ──▶ output file

Stages run concurrently in three threads with small bounded queues, so only a
couple of batches of frames ever sit on disk at once. Every temporary file lives
in a single job folder which is always deleted when the job ends - whether it
finished, failed or was cancelled. The source file is only ever read.
"""
from __future__ import annotations

import collections
import math
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image

from .media import VideoInfo, popen_kwargs, probe, run
from .paths import TEMP_PREFIX, Tools


# --------------------------------------------------------------------------- #
# Presets
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Style:
    key: str
    title: str
    description: str
    model: str
    scales: tuple[int, ...]


STYLES: dict[str, Style] = {
    "live": Style(
        "live", "Live-action / Photo",
        "Real-ESRGAN x4plus. Best for camera footage, photos, film, people and nature. "
        "Restores texture and removes compression noise. Slowest.",
        "realesrgan-x4plus", (4,)),
    "anime": Style(
        "anime", "Animation / 3D",
        "Real-ESRGAN AnimeVideo v3. Made for anime, cartoons, 3D renders, games and art: "
        "crisp lines, clean flat colours, temporally stable. Fastest.",
        "realesr-animevideov3", (2, 3, 4)),
    "anime_detail": Style(
        "anime_detail", "Animation (max detail)",
        "Real-ESRGAN x4plus-anime. Sharper and more detailed than AnimeVideo v3 for "
        "drawn content, but slower and may flicker slightly.",
        "realesrgan-x4plus-anime", (4,)),
}

TARGETS: dict[str, int] = {"1080p": 1080, "1440p": 1440, "4K": 2160}

QUALITY_CRF = {  # (x264, x265)
    "high": (20, 23),
    "very_high": (17, 20),
    "lossless_look": (14, 17),
}
QUALITY_LABELS = {
    "high": "High (smaller files)",
    "very_high": "Very high (recommended)",
    "lossless_look": "Visually lossless (large files)",
}
CODEC_LABELS = {
    "h264": "H.264 / MP4 (plays everywhere)",
    "h265": "H.265 / HEVC (about 40% smaller)",
}


@dataclass
class Plan:
    """Resolved geometry for a job."""
    src_w: int
    src_h: int
    out_w: int
    out_h: int
    model_scale: int
    upscaled_w: int
    upscaled_h: int

    @property
    def describe(self) -> str:
        return (f"{self.src_w}×{self.src_h} → AI ×{self.model_scale} "
                f"({self.upscaled_w}×{self.upscaled_h}) → {self.out_w}×{self.out_h}")


def _even(x: float) -> int:
    return max(2, int(round(x / 2.0)) * 2)


def make_plan(info: VideoInfo, target: str, style: Style) -> Plan:
    return make_plan_dims(info.width, info.height, target, style, float(info.sar), even=True)


def make_plan_dims(w: int, h: int, target: str, style: Style, sar: float = 1.0,
                   even: bool = True) -> Plan:
    """Output size for a w×h source.

    target is a resolution ("1080p", "1440p", "4K": applied to the short side, aspect kept)
    or a factor ("2x", "3x", "4x").
    """
    rnd = _even if even else (lambda x: max(1, int(round(x))))
    dw, dh = w * sar, float(h)
    if target.endswith("x"):
        k = float(target[:-1])
        out_w, out_h = rnd(dw * k), rnd(dh * k)
    else:
        t = TARGETS[target]
        if dw >= dh:          # landscape: target applies to height
            out_h = t
            out_w = rnd(dw * t / dh)
        else:                 # portrait: target applies to width (the short side)
            out_w = t
            out_h = rnd(dh * t / dw)
    short_src = min(w, h)
    short_out = min(out_w, out_h)
    scale = style.scales[-1]
    for s in style.scales:
        if short_src * s >= short_out * 0.98:
            scale = s
            break
    return Plan(w, h, out_w, out_h, scale, w * scale, h * scale)


# --------------------------------------------------------------------------- #
# Job description / progress reporting
# --------------------------------------------------------------------------- #
@dataclass
class JobConfig:
    source: Path
    output: Path                  # final file path (.mp4 or .mkv)
    target: str = "4K"
    style: str = "live"
    codec: str = "h264"
    quality: str = "very_high"
    gpu_id: int = 0
    tta: bool = False
    tile: int = 0                 # 0 = auto
    start: float | None = None    # preview: start time (s)
    length: float | None = None   # preview: clip length (s)
    work_dir: Path | None = None


@dataclass
class Progress:
    stage: str
    done: int = 0
    total: int = 0
    fps: float = 0.0
    eta: float | None = None
    elapsed: float = 0.0
    message: str = ""
    kind: str = "video"   # "video" | "image"

    @property
    def fraction(self) -> float:
        return 0.0 if self.total <= 0 else min(1.0, self.done / self.total)


class Cancelled(Exception):
    pass


class EngineError(RuntimeError):
    pass


@dataclass
class Callbacks:
    progress: Callable[[Progress], None] = lambda p: None
    log: Callable[[str], None] = lambda s: None
    frame: Callable[[str], None] = lambda path: None   # path of a fresh upscaled frame


@dataclass
class JobResult:
    output: Path
    plan: Plan
    info: VideoInfo
    audio_mode: str
    seconds: float
    frames: int


# --------------------------------------------------------------------------- #
# GPU discovery
# --------------------------------------------------------------------------- #
GPU_LINE = re.compile(r"^\[(\d+)\s+(.+?)\]\s+queueC=")


def list_gpus(tools: Tools) -> tuple[list[tuple[int, str]], str]:
    """Return ([(id, name)], error_text) by asking Real-ESRGAN for its devices."""
    if not tools.realesrgan:
        return [], "Real-ESRGAN is missing."
    tmp = Path(tempfile.mkdtemp(prefix="upscalestudio_gpu_"))
    try:
        Image.new("RGB", (16, 16), (128, 128, 128)).save(tmp / "a.png")
        try:
            res = run([tools.realesrgan, "-i", tmp / "a.png", "-o", tmp / "b.png",
                       "-n", "realesr-animevideov3", "-s", "2", "-m", tools.models_dir],
                      timeout=120)
        except subprocess.TimeoutExpired:
            return [], "GPU check timed out."
        text = (res.stderr + res.stdout).decode("utf-8", "replace")
        gpus = []
        for line in text.splitlines():
            m = GPU_LINE.match(line.strip())
            if m:
                gpus.append((int(m.group(1)), m.group(2).strip()))
        err = ""
        if not gpus:
            err = ("No Vulkan-capable GPU was found. Update your graphics driver "
                   "(NVIDIA, AMD or Intel).\n" + text.strip()[-400:])
        return gpus, err
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# The job
# --------------------------------------------------------------------------- #
MP4_AUDIO_OK = {"aac", "mp3", "ac3", "eac3", "alac", "opus", "flac", "mp2"}


def cleanup_stale_jobs(work_dir: Path) -> int:
    """Delete leftover job folders (only call when no job can be running)."""
    n = 0
    if work_dir.is_dir():
        for p in work_dir.glob(TEMP_PREFIX + "*"):
            shutil.rmtree(p, ignore_errors=True)
            n += 1
    return n


class UpscaleJob:
    def __init__(self, cfg: JobConfig, tools: Tools, callbacks: Callbacks | None = None):
        if not tools.ok:
            raise EngineError("Missing tools: " + ", ".join(tools.missing))
        self.cfg = cfg
        self.tools = tools
        self.cb = callbacks or Callbacks()
        self._stop = threading.Event()
        self._user_cancel = False
        self._error: BaseException | None = None
        self._procs: list[subprocess.Popen] = []
        self._lock = threading.Lock()
        self._done_frames = 0
        self._t0 = 0.0
        self._files: list = []

    # ---- control -------------------------------------------------------- #
    def cancel(self) -> None:
        self._user_cancel = True
        self._abort()

    @property
    def cancelled(self) -> bool:
        return self._user_cancel

    def _abort(self, err: BaseException | None = None) -> None:
        if err is not None and self._error is None:
            self._error = err
        self._stop.set()
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            try:
                if p.poll() is None:
                    p.kill()
            except OSError:
                pass

    def _popen(self, cmd: list, **kw) -> subprocess.Popen:
        self.cb.log("$ " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in cmd))
        p = subprocess.Popen([str(c) for c in cmd], **popen_kwargs(), **kw)
        with self._lock:
            self._procs.append(p)
        if self._stop.is_set():
            p.kill()
        return p

    def _check(self) -> None:
        if self._stop.is_set():
            if self._error is not None:
                raise self._error
            raise Cancelled()

    def _put(self, q: queue.Queue, item) -> None:
        while True:
            self._check()
            try:
                q.put(item, timeout=0.2)
                return
            except queue.Full:
                continue

    def _get(self, q: queue.Queue):
        while True:
            self._check()
            try:
                return q.get(timeout=0.2)
            except queue.Empty:
                continue

    # ---- main entry ----------------------------------------------------- #
    def run(self) -> JobResult:
        cfg = self.cfg
        work_root = Path(cfg.work_dir or tempfile.gettempdir())
        work_root.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=work_root))
        self._t0 = time.monotonic()
        try:
            return self._run(tmp)
        except Cancelled:
            if self._error is not None and not self._user_cancel:
                raise self._error
            raise
        except BaseException as e:
            if self._user_cancel:
                raise Cancelled() from e
            raise
        finally:
            self._abort()  # make sure every child process is gone
            for p in self._procs:
                try:
                    p.wait(timeout=10)
                except Exception:
                    pass
            for f in self._files:
                try:
                    f.close()
                except OSError:
                    pass
            shutil.rmtree(tmp, ignore_errors=True)

    def _emit(self, stage: str, total: int, message: str = "") -> None:
        el = time.monotonic() - self._t0
        done = self._done_frames
        fps = done / self._upscale_elapsed() if done and self._upscale_elapsed() > 0 else 0.0
        eta = (total - done) / fps if fps > 0 and total > done else None
        self.cb.progress(Progress(stage, done, total, fps, eta, el, message))

    def _upscale_elapsed(self) -> float:
        return time.monotonic() - getattr(self, "_t_upscale", self._t0)

    def _run(self, tmp: Path) -> JobResult:
        cfg, tools = self.cfg, self.tools
        style = STYLES[cfg.style]
        self.cb.progress(Progress("Analyzing video…"))
        info = probe(tools.ffprobe, cfg.source)
        plan = make_plan(info, cfg.target, style)
        self.cb.log(f"Source: {info.width}x{info.height} {info.vcodec} {info.fps_float:.3f} fps, "
                    f"{info.duration:.2f}s, audio={info.audio_codecs}")
        self.cb.log(f"Plan: {plan.describe}  model={style.model}")

        start = max(0.0, cfg.start or 0.0)
        length = cfg.length
        if length is not None:
            length = max(0.2, min(length, max(0.2, info.duration - start)))
            total = max(1, int(math.ceil(length * info.fps_float)))
        else:
            total = info.frames

        # Batch size: keep roughly <= 1.5 GB of uncompressed upscaled pixels per batch.
        px = plan.upscaled_w * plan.upscaled_h * 3
        batch = int(max(8, min(240, 1.5e9 // max(px, 1))))
        self.cb.log(f"Batch size: {batch} frames, ~{total} frames total")

        in_root, out_root = tmp / "in", tmp / "out"
        in_root.mkdir()
        out_root.mkdir()
        video_tmp = tmp / "video.mp4"

        # ---- decoder ----
        matrix = "auto"
        if not info.color_space or info.color_space in ("unknown", "reserved"):
            matrix = "bt709" if min(info.width, info.height) >= 720 else "smpte170m"
        vf = []
        if info.interlaced:
            vf.append("bwdif=mode=send_frame")
        vf.append(f"scale={info.width}:{info.height}:flags=bicubic:in_color_matrix={matrix}")
        vf.append("format=rgb24")
        dec_cmd = [tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
        if start > 0:
            dec_cmd += ["-ss", f"{start:.3f}"]
        dec_cmd += ["-i", cfg.source]
        if length is not None:
            dec_cmd += ["-t", f"{length:.3f}"]
        dec_cmd += ["-map", "0:v:0", "-vf", ",".join(vf), "-r", info.fps_str,
                    "-fps_mode", "cfr", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        dec_err = open(tmp / "decoder.log", "wb")
        self._files.append(dec_err)
        dec = self._popen(dec_cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=dec_err, bufsize=0)

        # ---- encoder ----
        crf264, crf265 = QUALITY_CRF.get(cfg.quality, QUALITY_CRF["very_high"])
        if cfg.codec == "h265":
            vcodec = ["-c:v", "libx265", "-preset", "medium", "-crf", str(crf265),
                      "-tag:v", "hvc1", "-x265-params", "log-level=error"]
        else:
            vcodec = ["-c:v", "libx264", "-preset", "slow", "-crf", str(crf264),
                      "-profile:v", "high"]
        enc_vf = (f"scale={plan.out_w}:{plan.out_h}:flags=lanczos+accurate_rnd+full_chroma_int:"
                  f"out_color_matrix=bt709:out_range=tv,setsar=1,format=yuv420p")
        enc_cmd = [tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                   "-f", "image2pipe", "-framerate", info.fps_str, "-c:v", "png", "-i", "pipe:0",
                   "-vf", enc_vf, *vcodec,
                   "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                   "-color_range", "tv", "-an", video_tmp]
        enc_err = open(tmp / "encoder.log", "wb")
        self._files.append(enc_err)
        enc = self._popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                          stderr=enc_err)

        q_in: queue.Queue = queue.Queue(maxsize=1)
        q_out: queue.Queue = queue.Queue(maxsize=1)
        frame_bytes = info.width * info.height * 3
        produced = [0]

        def producer():
            try:
                idx = 0
                bno = 0
                eof = False
                while not eof:
                    self._check()
                    bdir = in_root / f"{bno:06d}"
                    bdir.mkdir()
                    n = 0
                    while n < batch:
                        buf = _read_exact(dec.stdout, frame_bytes)
                        if buf is None:
                            eof = True
                            break
                        Image.frombuffer("RGB", (info.width, info.height), buf, "raw", "RGB", 0, 1) \
                            .save(bdir / f"{idx:08d}.png", compress_level=1)
                        idx += 1
                        n += 1
                    if n == 0:
                        shutil.rmtree(bdir, ignore_errors=True)
                        break
                    produced[0] = idx
                    self._put(q_in, (bno, bdir, n))
                    bno += 1
                dec.wait()
                self._check()
                if idx == 0:
                    raise EngineError("FFmpeg could not decode any frames.\n" +
                                      _tail(tmp / "decoder.log"))
                self._put(q_in, None)
            except Cancelled:
                pass
            except BaseException as e:  # noqa: BLE001
                self._abort(e if not self._stop.is_set() else None)

        def consumer():
            try:
                while True:
                    item = self._get(q_out)
                    if item is None:
                        break
                    odir = item
                    for f in sorted(odir.glob("*.png")):
                        self._check()
                        data = f.read_bytes()
                        try:
                            enc.stdin.write(data)
                        except (BrokenPipeError, OSError):
                            raise EngineError("The video encoder stopped unexpectedly.\n" +
                                              _tail(tmp / "encoder.log"))
                    shutil.rmtree(odir, ignore_errors=True)
                enc.stdin.close()
            except Cancelled:
                pass
            except BaseException as e:  # noqa: BLE001
                self._abort(e if not self._stop.is_set() else None)

        t_prod = threading.Thread(target=producer, name="decode", daemon=True)
        t_cons = threading.Thread(target=consumer, name="encode", daemon=True)
        t_prod.start()
        t_cons.start()

        # ---- upscaler (this thread) ----
        self._t_upscale = time.monotonic()
        self._emit("Upscaling", total)
        last_frame_emit = 0.0
        while True:
            item = self._get(q_in)
            if item is None:
                break
            bno, bdir, n = item
            odir = out_root / f"{bno:06d}"
            odir.mkdir()
            cmd = [tools.realesrgan, "-i", bdir, "-o", odir, "-n", style.model,
                   "-s", str(plan.model_scale), "-m", tools.models_dir,
                   "-g", str(cfg.gpu_id), "-t", str(cfg.tile), "-f", "png", "-j", "1:2:2"]
            if cfg.tta:
                cmd.append("-x")
            proc = self._popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE)
            tail: collections.deque[str] = collections.deque(maxlen=40)
            t_err = threading.Thread(target=_drain, args=(proc.stderr, tail), daemon=True)
            t_err.start()
            base = self._done_frames
            while proc.poll() is None:
                if self._stop.wait(0.4):
                    break
                cnt = sum(1 for _ in odir.glob("*.png"))
                self._done_frames = base + max(0, cnt - 1)
                self._emit("Upscaling", total)
            proc.wait()
            t_err.join(timeout=5)
            self._check()
            outs = sorted(odir.glob("*.png"))
            if proc.returncode != 0 or len(outs) != n:
                raise EngineError(_resr_error(list(tail), proc.returncode, len(outs), n))
            shutil.rmtree(bdir, ignore_errors=True)
            self._done_frames = base + n
            if total < self._done_frames:
                total = self._done_frames
            now = time.monotonic()
            if now - last_frame_emit > 1.0:
                last_frame_emit = now
                snap = tmp / f"live_{bno % 2}.png"
                try:
                    shutil.copyfile(outs[len(outs) // 2], snap)
                    self.cb.frame(str(snap))
                except OSError:
                    pass
            self._emit("Upscaling", total)
            self._put(q_out, odir)

        # Real frame count is now known exactly.
        total = self._done_frames
        self._put(q_out, None)
        self._emit("Encoding video…", total)
        while t_cons.is_alive():
            t_cons.join(timeout=0.3)
            self._check()
        while enc.poll() is None:
            self._check()
            time.sleep(0.2)
        self._check()
        dec_err.close()
        enc_err.close()
        if enc.returncode != 0 or not video_tmp.is_file():
            raise EngineError("Video encoding failed.\n" + _tail(tmp / "encoder.log"))

        # ---- mux audio ----
        self._emit("Adding original audio…", total)
        final_tmp, audio_mode = self._mux(tmp, video_tmp, info, start, length)

        # ---- deliver ----
        self._check()
        out = _unique_path(cfg.output.with_suffix(final_tmp.suffix))
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(final_tmp), str(out))
        secs = time.monotonic() - self._t0
        self.cb.log(f"Done in {secs:.1f}s -> {out}")
        self._emit("Done", total)
        return JobResult(out, plan, info, audio_mode, secs, total)

    def _mux(self, tmp: Path, video_tmp: Path, info: VideoInfo, start: float,
             length: float | None) -> tuple[Path, str]:
        ff = self.tools.ffmpeg
        if not info.has_audio:
            out = tmp / "final.mp4"
            res = run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", video_tmp,
                       "-map", "0:v:0", "-c", "copy", "-movflags", "+faststart", out], timeout=None)
            if res.returncode != 0:
                raise EngineError("Could not finalize the video.\n" + res.stderr.decode("utf-8", "replace")[-600:])
            return out, "none"

        src_in = []
        if start > 0:
            src_in += ["-ss", f"{start:.3f}"]
        src_in += ["-i", self.cfg.source]
        if length is not None:
            src_in += ["-t", f"{length:.3f}"]
        common = [ff, "-hide_banner", "-loglevel", "error", "-y", "-i", video_tmp, *src_in,
                  "-map", "0:v:0", "-map", "1:a", "-map_metadata", "1", "-c:v", "copy"]
        mp4_ok = all(c in MP4_AUDIO_OK for c in info.audio_codecs)
        attempts: list[tuple[str, list, str]] = []
        if mp4_ok:
            attempts.append(("copy", ["-c:a", "copy", "-movflags", "+faststart"], ".mp4"))
        # MKV can hold any audio codec bit-for-bit (PCM, DTS, TrueHD…).
        attempts.append(("copy", ["-c:a", "copy"], ".mkv"))
        attempts.append(("aac", ["-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart"], ".mp4"))
        last_err = ""
        for mode, args, ext in attempts:
            self._check()
            out = tmp / f"final{ext}"
            res = run([*common, *args, out], timeout=None)
            if res.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                if mode == "copy":
                    self.cb.log(f"Audio: original stream(s) copied untouched into {ext}")
                else:
                    self.cb.log("Audio: original codec could not be stored; re-encoded to AAC 320k")
                return out, mode
            last_err = res.stderr.decode("utf-8", "replace")[-600:]
            self.cb.log(f"Mux attempt ({mode}{ext}) failed: {last_err.strip()}")
            try:
                out.unlink()
            except OSError:
                pass
        raise EngineError("Could not add the audio track.\n" + last_err)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _read_exact(stream, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return bytes(buf)


def _drain(stream, tail: collections.deque) -> None:
    try:
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if line and not re.fullmatch(r"[\d.]+%", line):
                tail.append(line)
    except (OSError, ValueError):
        pass


def _tail(path: Path, n: int = 800) -> str:
    try:
        return path.read_text("utf-8", "replace")[-n:].strip()
    except OSError:
        return ""


def _resr_error(lines: list[str], code: int, got: int, want: int) -> str:
    text = "\n".join(lines[-12:])
    low = text.lower()
    hint = ""
    if "vkcreateinstance" in low or "invalid gpu" in low or "no vulkan" in low:
        hint = "No usable Vulkan GPU was found. Update your graphics driver, or pick another GPU in Advanced settings."
    elif "out of memory" in low or "vk_error_out_of_device_memory" in low:
        hint = "The GPU ran out of memory. Set a smaller tile size (e.g. 128) in Advanced settings."
    else:
        hint = "The AI upscaler failed."
    return f"{hint}\n(exit code {code}, {got}/{want} frames)\n{text}".strip()


def _unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    i = 2
    while True:
        q = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not q.exists():
            return q
        i += 1


def default_output_name(source: Path, target: str, style: str, ext: str = ".mp4") -> str:
    tag = {"live": "live", "anime": "anim", "anime_detail": "animHQ"}.get(style, style)
    stem = re.sub(r"[\\/:*?\"<>|]+", "_", source.stem)
    return f"{stem}_{target}_{tag}{ext}"
