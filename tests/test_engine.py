"""Pipeline tests using a stand-in upscaler (tests/fake_tools) and the system FFmpeg.

Run:  python -m pytest tests -q      (or simply: python tests/test_engine.py)
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["UPSCALE_STUDIO_TOOLS"] = str(ROOT / "tests" / "fake_tools")

from upscale_studio.engine import (Callbacks, Cancelled, JobConfig, UpscaleJob,  # noqa: E402
                                   list_gpus, make_plan, STYLES)
from upscale_studio.library import Library  # noqa: E402
from upscale_studio.media import probe  # noqa: E402
from upscale_studio.paths import TEMP_PREFIX, find_tools  # noqa: E402

TOOLS = find_tools()


def ff(*args):
    subprocess.run([str(TOOLS.ffmpeg), "-loglevel", "error", "-y", *map(str, args)], check=True)


def make_videos(d: Path) -> dict[str, Path]:
    d.mkdir(parents=True, exist_ok=True)
    v = {
        "clip": d / "clip.mp4",
        "pcm": d / "portrait_pcm.mov",
        "noaudio": d / "noaudio.mp4",
        "rot": d / "rotated.mp4",
    }
    ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24", "-f", "lavfi",
       "-i", "sine=frequency=440:sample_rate=48000", "-t", "3", "-c:v", "libx264",
       "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", v["clip"])
    ff("-f", "lavfi", "-i", "mandelbrot=size=240x320:rate=25", "-f", "lavfi", "-i", "sine=frequency=300",
       "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", v["pcm"])
    ff("-f", "lavfi", "-i", "testsrc=size=200x150:rate=30", "-t", "1.5", "-c:v", "libx264",
       "-pix_fmt", "yuv420p", v["noaudio"])
    # Phone-style rotation metadata: stored 320x180, displayed as 180x320.
    ff("-display_rotation", "90", "-i", v["clip"], "-c", "copy", v["rot"])
    return v


def stream_summary(p: Path) -> dict:
    out = subprocess.run([str(TOOLS.ffprobe), "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,width,height,nb_frames,sample_rate,channels",
                          "-of", "compact", str(p)], capture_output=True, text=True).stdout
    return {"raw": out}


def run_job(cfg: JobConfig, cancel_after: float | None = None):
    progress = []
    frames = []
    job = UpscaleJob(cfg, TOOLS, Callbacks(progress=progress.append, log=lambda s: None,
                                           frame=frames.append))
    if cancel_after is not None:
        threading.Timer(cancel_after, job.cancel).start()
    return job, job.run(), progress, frames


def test_all(tmp: Path):
    vids = make_videos(tmp / "src")
    out = tmp / "out"
    work = tmp / "work"
    src_bytes = {k: p.read_bytes() for k, p in vids.items()}

    assert list_gpus(TOOLS)[0] == [(0, "Fake Test GPU")]

    # 1) Landscape 180p -> 1080p, anime model picks x4? 180*4=720 <1080 -> x4 (max), then lanczos.
    info = probe(TOOLS.ffprobe, vids["clip"])
    plan = make_plan(info, "1080p", STYLES["anime"])
    assert (plan.out_w, plan.out_h, plan.model_scale) == (1920, 1080, 4), plan
    job, res, prog, frames = run_job(JobConfig(vids["clip"], out / "clip_1080.mp4", target="1080p",
                                               style="anime", work_dir=work))
    s = stream_summary(res.output)["raw"]
    print("clip ->", res.output.name, res.audio_mode, s.replace("\n", " | "))
    assert "width=1920|height=1080" in s and "codec_name=aac" in s and res.audio_mode == "copy"
    assert res.frames == 72, res.frames
    assert prog[-1].stage == "Done"

    # 2) Audio is bit-identical to the source (stream copy).
    def audio_md5(p):
        return subprocess.run([str(TOOLS.ffmpeg), "-v", "error", "-i", str(p), "-map", "0:a",
                               "-c", "copy", "-f", "md5", "-"], capture_output=True, text=True).stdout
    assert audio_md5(res.output) == audio_md5(vids["clip"]), "audio was modified"

    # 3) Portrait + PCM audio -> must land in .mkv with untouched PCM, 4K short side = 2160.
    job, res, *_ = run_job(JobConfig(vids["pcm"], out / "pcm_4k.mp4", target="4K", style="live",
                                     codec="h265", work_dir=work))
    s = stream_summary(res.output)["raw"]
    print("pcm  ->", res.output.name, res.audio_mode, s.replace("\n", " | "))
    assert res.output.suffix == ".mkv" and "pcm_s16le" in s and "width=2160|height=2880" in s
    assert "hevc" in s

    # 4) No audio + 1440p.
    job, res, *_ = run_job(JobConfig(vids["noaudio"], out / "noaudio.mp4", target="1440p",
                                     style="anime", work_dir=work))
    s = stream_summary(res.output)["raw"]
    print("noau ->", res.output.name, res.audio_mode, s.replace("\n", " | "))
    assert "width=1920|height=1440" in s and "audio" not in s

    # 5) Rotated phone video -> output upright (portrait) at 1080p.
    job, res, *_ = run_job(JobConfig(vids["rot"], out / "rot.mp4", target="1080p", style="anime",
                                     work_dir=work))
    s = stream_summary(res.output)["raw"]
    print("rot  ->", res.output.name, s.replace("\n", " | "))
    assert "width=1080|height=1920" in s

    # 6) Preview clip: 1s from t=1.0 -> 24 frames.
    job, res, *_ = run_job(JobConfig(vids["clip"], out / "preview.mp4", target="1080p", style="anime",
                                     start=1.0, length=1.0, work_dir=work))
    print("prev ->", res.frames, "frames")
    assert res.frames == 24

    # 7) Name collision -> " (2)".
    job, res, *_ = run_job(JobConfig(vids["noaudio"], out / "noaudio.mp4", target="1080p",
                                     style="anime", work_dir=work))
    assert res.output.name == "noaudio (2).mp4", res.output

    # 8) Cancel mid-way: raises Cancelled, leaves no temp folder and no output.
    os.environ["FAKE_RESR_DELAY"] = "0.05"
    before = set(out.iterdir())
    t0 = time.time()
    try:
        run_job(JobConfig(vids["clip"], out / "cancel.mp4", target="4K", style="live",
                          work_dir=work), cancel_after=1.5)
        raise AssertionError("expected Cancelled")
    except Cancelled:
        pass
    finally:
        os.environ.pop("FAKE_RESR_DELAY", None)
    print(f"cancel took {time.time() - t0:.1f}s")
    assert set(out.iterdir()) == before, "cancel left output behind"

    # 9) Temp folders always cleaned up; sources untouched.
    leftovers = list(work.glob(TEMP_PREFIX + "*"))
    assert not leftovers, leftovers
    for k, p in vids.items():
        assert p.read_bytes() == src_bytes[k], f"source {k} modified"

    # 10) Library: scan, enrich (thumb+probe), rename, forget.
    lib = Library(TOOLS, data_dir=tmp / "appdata")
    entries = lib.scan(out)
    assert len(entries) == 6, [e.name for e in entries]
    for e in entries:
        lib.enrich(e)
        assert e.thumb and Path(e.thumb).is_file() and e.width > 0, e
    e = next(x for x in entries if x.name == "clip_1080.mp4")
    new = lib.rename(e, "My Clip")
    assert new.name == "My Clip.mp4" and new.is_file()
    again = {x.name: x for x in lib.scan(out)}
    assert again["My Clip.mp4"].probed and again["My Clip.mp4"].width == 1920
    print("library OK:", sorted(again))


if __name__ == "__main__":
    import shutil
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="us_test_"))
    try:
        test_all(d)
        print("ALL TESTS PASSED")
    finally:
        shutil.rmtree(d, ignore_errors=True)
