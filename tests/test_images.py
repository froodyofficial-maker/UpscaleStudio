"""Picture pipeline tests with the stand-in upscaler.   python tests/test_images.py"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["UPSCALE_STUDIO_TOOLS"] = str(ROOT / "tests" / "fake_tools")

from PIL import Image, ImageCms  # noqa: E402

from upscale_studio.engine import Callbacks, Cancelled  # noqa: E402
from upscale_studio.image_engine import ImageJob, ImageJobConfig, describe_image  # noqa: E402
from upscale_studio.library import Library  # noqa: E402
from upscale_studio.paths import TEMP_PREFIX, find_tools  # noqa: E402

TOOLS = find_tools()


def make_images(d: Path) -> dict[str, Path]:
    d.mkdir(parents=True, exist_ok=True)
    out = {}
    # Phone photo: stored 300x200 landscape, EXIF says "rotate 90" -> shown 200x300 portrait.
    im = Image.linear_gradient("L").resize((300, 200)).convert("RGB")
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "TestCam"
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    out["photo"] = d / "photo.jpg"
    im.save(out["photo"], quality=90, exif=exif.tobytes(), icc_profile=srgb)
    # Transparent PNG logo.
    logo = Image.new("RGBA", (120, 80), (0, 0, 0, 0))
    for x in range(30, 90):
        for y in range(20, 60):
            logo.putpixel((x, y), (255, 80, 40, 255))
    out["logo"] = d / "logo.png"
    logo.save(out["logo"])
    # Plain small screenshot-like webp + a bmp.
    out["shot"] = d / "shot.webp"
    Image.new("RGB", (320, 180), (20, 120, 200)).save(out["shot"])
    out["bmp"] = d / "old.bmp"
    Image.new("RGB", (64, 48), (200, 200, 0)).save(out["bmp"])
    out["broken"] = d / "broken.jpg"
    out["broken"].write_bytes(b"not really a jpeg")
    return out


def run(cfg, cancel_after=None):
    prog = []
    job = ImageJob(cfg, TOOLS, Callbacks(progress=prog.append))
    if cancel_after is not None:
        threading.Timer(cancel_after, job.cancel).start()
    return job.run(), prog


def test_all(tmp: Path):
    imgs = make_images(tmp / "src")
    before = {k: p.read_bytes() for k, p in imgs.items()}
    out, work = tmp / "out", tmp / "work"

    assert describe_image(imgs["photo"])[:2] == (200, 300)

    # 1) EXIF-rotated photo, 4x, PNG: upright, metadata kept, orientation reset.
    res, prog = run(ImageJobConfig([imgs["photo"]], out, target="4x", style="live", fmt="png",
                                   work_dir=work))
    o = res.items[0].output
    with Image.open(o) as im:
        print("photo ->", o.name, im.size, im.mode)
        assert im.size == (800, 1200) and o.suffix == ".png"
        ex = im.getexif()
        assert ex.get(0x0112) == 1 and ex.get(0x010F) == "TestCam", dict(ex)
        assert im.info.get("icc_profile"), "ICC profile lost"
    assert prog[-1].stage == "Done" and any(0 < p.done < p.total for p in prog), \
        [(p.done, p.total) for p in prog]

    # 2) Transparent PNG with the animation model x2 keeps alpha.
    res, _ = run(ImageJobConfig([imgs["logo"]], out, target="2x", style="anime", fmt="png",
                                work_dir=work))
    assert res.items[0].plan.model_scale == 2
    with Image.open(res.items[0].output) as im:
        print("logo  ->", res.items[0].output.name, im.size, im.mode)
        assert im.size == (240, 160) and im.mode == "RGBA"
        assert im.getpixel((0, 0))[3] == 0 and im.getpixel((120, 80))[3] == 255

    # 3) Batch: resolution target, JPEG output, one broken file is skipped.
    res, _ = run(ImageJobConfig([imgs["shot"], imgs["broken"], imgs["bmp"]], out, target="1080p",
                                style="anime", fmt="jpg", work_dir=work))
    sizes = {r.source.name: Image.open(r.output).size for r in res.items}
    print("batch ->", sizes, "failures:", [(p.name, m[:40]) for p, m in res.failures])
    assert sizes == {"shot.webp": (1920, 1080), "old.bmp": (1440, 1080)}
    assert [p.name for p, _ in res.failures] == ["broken.jpg"]
    assert all(r.output.suffix == ".jpg" for r in res.items)

    # 4) Transparent PNG saved as JPEG -> flattened on white.
    res, _ = run(ImageJobConfig([imgs["logo"]], out, target="2x", style="anime", fmt="jpg",
                                work_dir=work))
    with Image.open(res.items[0].output) as im:
        assert im.mode == "RGB" and im.getpixel((0, 0)) == (255, 255, 255)

    # 5) Cancel.
    os.environ["FAKE_RESR_DELAY"] = "2"
    n_before = len(list(out.iterdir()))
    try:
        run(ImageJobConfig([imgs["shot"], imgs["bmp"]], out, target="4x", work_dir=work),
            cancel_after=0.8)
        raise AssertionError("expected Cancelled")
    except Cancelled:
        pass
    finally:
        os.environ.pop("FAKE_RESR_DELAY", None)
    assert len(list(out.iterdir())) == n_before

    # 6) Cleanup + sources untouched.
    assert not list(work.glob(TEMP_PREFIX + "*"))
    for k, p in imgs.items():
        assert p.read_bytes() == before[k], k

    # 7) Library lists pictures with real thumbnails and sizes.
    lib = Library(TOOLS, data_dir=tmp / "appdata")
    entries = lib.scan(out)
    for e in entries:
        lib.enrich(e)
    pics = [e for e in entries if e.kind == "image"]
    assert len(pics) == len(entries) == 5, [e.name for e in entries]
    assert all(e.width and e.thumb and Path(e.thumb).is_file() for e in pics)
    print("library ->", sorted((e.name, e.width, e.height) for e in pics))


if __name__ == "__main__":
    d = Path(tempfile.mkdtemp(prefix="us_img_"))
    try:
        test_all(d)
        print("ALL IMAGE TESTS PASSED")
    finally:
        shutil.rmtree(d, ignore_errors=True)
