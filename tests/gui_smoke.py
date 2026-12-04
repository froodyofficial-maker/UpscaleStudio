"""Drive the real GUI end-to-end (offscreen) with the stand-in upscaler and save screenshots.

    QT_QPA_PLATFORM=offscreen python tests/gui_smoke.py <screenshot_dir>
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["UPSCALE_STUDIO_TOOLS"] = str(ROOT / "tests" / "fake_tools")
shots = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp())
shots.mkdir(parents=True, exist_ok=True)
home = Path(tempfile.mkdtemp(prefix="us_home_"))
os.environ["HOME"] = str(home)
os.environ["XDG_DATA_HOME"] = str(home / "data")
os.environ["FAKE_RESR_DELAY"] = "0.03"

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from tests.test_engine import make_videos  # noqa: E402
from upscale_studio.gui.style import QSS, apply_palette  # noqa: E402
from upscale_studio.gui.main_window import MainWindow  # noqa: E402
from upscale_studio.gui import upscale_page as up  # noqa: E402
from upscale_studio.paths import find_tools  # noqa: E402
from upscale_studio.settings import Settings  # noqa: E402

app = QApplication(sys.argv)
app.setStyle("Fusion")
apply_palette(app)
app.setStyleSheet(QSS)
vids = make_videos(home / "src")
# A longer, more "real" looking source for the screenshots.
src = home / "src" / "Holiday clip.mp4"
import subprocess  # noqa: E402
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                "life=s=320x180:mold=10:r=24:ratio=0.5:death_color=#2a1b6b:life_color=#ffd166,"
                "scale=640:360:flags=neighbor", "-f", "lavfi", "-i", "sine=440", "-t", "6",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-vf", "scale=480:270", "-c:a", "aac",
                str(src)], check=True)

settings = Settings()
win = MainWindow(find_tools(), settings)
win.resize(1440, 900)
win.show()
page = win.upscale_page
log = []

# Auto-answer modal dialogs.
_orig_exec = QDialog.exec


def fake_exec(self):
    name = type(self).__name__
    log.append(f"dialog: {name}")
    if isinstance(self, up.PreviewDialog):
        def snap():
            self.grab().save(str(shots / "3_preview_dialog.png"))
            self.btn_full.click()   # "Looks good: upscale the full video"
        QTimer.singleShot(2500, snap)
        return _orig_exec(self)
    if isinstance(self, up.ImageResultDialog):
        def snap_img():
            self.grab().save(str(shots / "7_picture_result.png"))
            self.done(up.ImageResultDialog.SHOW_LIBRARY)
        QTimer.singleShot(2000, snap_img)
        return _orig_exec(self)
    if isinstance(self, QMessageBox):
        log.append(f"  text: {self.text()}")
        QTimer.singleShot(300, lambda: self.done(0))
        return _orig_exec(self)
    return _orig_exec(self)


QDialog.exec = fake_exec
QMessageBox.exec = fake_exec


def step(ms, fn):
    QTimer.singleShot(ms, fn)


def s1():
    win.grab().save(str(shots / "0_empty.png"))
    page.load_source(src)


def s2():
    page.adv_toggle.click()
    win.grab().save(str(shots / "1_loaded.png"))
    assert page.info is not None, "probe failed"
    page.start_preview()


def wait_idle(next_fn, then_ms=300):
    def check():
        if page.busy:
            QTimer.singleShot(200, check)
        else:
            QTimer.singleShot(then_ms, next_fn)
    QTimer.singleShot(400, check)


def s3():
    # The full upscale must have been started by the preview dialog's button.
    assert page.busy and page.thread and not page.thread.preview, "full job did not start"
    log.append("full job started from preview dialog")
    QTimer.singleShot(2500, lambda: win.grab().save(str(shots / "2_running.png")))
    wait_idle(s4, 1500)


def s4():
    win.grab().save(str(shots / "4_done.png"))
    win.go(1)
    QTimer.singleShot(2500, s5)


def s5():
    lp = win.library_page
    n = lp.model.rowCount()
    log.append(f"library rows: {n}")
    if n:
        lp.view.setCurrentIndex(lp.model.index(0, 0))
    QTimer.singleShot(1500, s6)


def s6():
    win.grab().save(str(shots / "5_library.png"))
    # ---- pictures ----
    from PIL import Image
    d = home / "src"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240",
                    "-frames:v", "1", str(d / "frame.png")], check=True)
    im = Image.open(d / "frame.png").convert("RGB").transpose(Image.ROTATE_270)  # stored sideways
    ex = Image.Exif()
    ex[0x0112] = 6  # viewer rotates it back upright
    im.save(d / "Beach photo.jpg", quality=80, exif=ex.tobytes())
    logo = Image.new("RGBA", (160, 100), (0, 0, 0, 0))
    for x in range(20, 140):
        for y in range(20, 80):
            if (x - 80) ** 2 / 3600 + (y - 50) ** 2 / 900 <= 1:
                logo.putpixel((x, y), (124, 92, 255, 255))
    logo.save(d / "logo.png")
    win.go(0)
    page.load_sources([d / "Beach photo.jpg", d / "logo.png"])
    QTimer.singleShot(1500, s7)


def s7():
    assert page.mode == "image" and len(page.images) == 2, (page.mode, page.images)
    w, h = page.images[0][1:3]
    log.append(f"picture mode: {len(page.images)} images, first {w}x{h}, button '{page.btn_start.text()}'")
    win.grab().save(str(shots / "6_pictures_loaded.png"))
    page.start_full()
    wait_idle(s8, 3500)


def s8():
    lp = win.library_page
    log.append(f"library rows after pictures: {lp.model.rowCount()}, on page {win.stack.currentIndex()}")
    QTimer.singleShot(1500, s9)


def s9():
    win.grab().save(str(shots / "8_library_pictures.png"))
    print("\n".join(log))
    print("stage:", page.stage.text(), "|", page.stats.text())
    out = Path(settings.get("output_dir"))
    print("outputs:", sorted(p.name for p in out.iterdir()))
    win.close()
    app.quit()


step(500, s1)
step(2500, s2)


def wait_full_started():
    if page.busy and page.thread and not page.thread.preview:
        s3()
    else:
        QTimer.singleShot(200, wait_full_started)


QTimer.singleShot(4000, wait_full_started)
QTimer.singleShot(420000, app.quit)  # safety
app.exec()
shutil.rmtree(home, ignore_errors=True)
