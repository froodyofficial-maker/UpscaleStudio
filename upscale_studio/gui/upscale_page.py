"""The 'Upscale' page: pick a video or pictures, choose settings, preview, run."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from PySide6.QtCore import QThread, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QRadioButton,
                               QScrollArea, QSlider, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from ..engine import (CODEC_LABELS, QUALITY_LABELS, STYLES, TARGETS, Callbacks, Cancelled,
                      JobConfig, JobResult, UpscaleJob, default_output_name, list_gpus, make_plan,
                      make_plan_dims)
from ..image_engine import (IMAGE_FORMATS, IMAGE_TARGETS, ImageBatchResult, ImageJob,
                            ImageJobConfig, describe_image)
from ..media import (IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, MediaError, VideoInfo, fmt_duration,
                     fmt_size, grab_frame, is_image, probe, thumbnail_time)
from ..paths import Tools, app_data_dir
from ..settings import Settings
from .widgets import CompareView, ImageView, VideoPlayer, card, label


# --------------------------------------------------------------------------- #
# Background threads
# --------------------------------------------------------------------------- #
class JobThread(QThread):
    progress = Signal(object)
    log = Signal(str)
    frame = Signal(str)
    succeeded = Signal(object)
    failed = Signal(str)
    was_cancelled = Signal()

    def __init__(self, cfg: JobConfig | ImageJobConfig, tools: Tools, preview: bool):
        super().__init__()
        self.cfg = cfg
        self.preview = preview
        self.is_image = isinstance(cfg, ImageJobConfig)
        cbs = Callbacks(progress=self.progress.emit, log=self.log.emit, frame=self.frame.emit)
        self.job = ImageJob(cfg, tools, cbs) if self.is_image else UpscaleJob(cfg, tools, cbs)

    def cancel(self):
        self.job.cancel()

    def run(self):
        try:
            res = self.job.run()
            self.succeeded.emit(res)
        except Cancelled:
            self.was_cancelled.emit()
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e) or e.__class__.__name__)


class GpuThread(QThread):
    done = Signal(list, str)

    def __init__(self, tools: Tools):
        super().__init__()
        self.tools = tools

    def run(self):
        gpus, err = list_gpus(self.tools)
        self.done.emit(gpus, err)


class ProbeThread(QThread):
    done = Signal(object, str, str)  # info, thumb, error

    def __init__(self, tools: Tools, path: Path, thumb: Path):
        super().__init__()
        self.tools, self.path, self.thumb = tools, path, thumb

    def run(self):
        try:
            info = probe(self.tools.ffprobe, self.path)
        except MediaError as e:
            self.done.emit(None, "", str(e))
            return
        ok = grab_frame(self.tools.ffmpeg, self.path, thumbnail_time(info.duration), self.thumb,
                        max_width=960)
        self.done.emit(info, str(self.thumb) if ok else "", "")


class ImageProbeThread(QThread):
    done = Signal(list, list)  # [(path, w, h, fmt, alpha, size)], [(path, error)]

    def __init__(self, paths: list[Path]):
        super().__init__()
        self.paths = paths

    def run(self):
        ok, bad = [], []
        for p in self.paths:
            try:
                w, h, fmt, alpha = describe_image(p)
                ok.append((p, w, h, fmt, alpha, p.stat().st_size))
            except Exception as e:  # noqa: BLE001
                bad.append((p, str(e) or "unreadable"))
        self.done.emit(ok, bad)


class ImageResultDialog(QDialog):
    """Before/after for finished pictures."""
    SHOW_LIBRARY, OPEN_FOLDER = 10, 11

    def __init__(self, parent, res: ImageBatchResult):
        super().__init__(parent)
        self.res = res
        self.setWindowTitle("Pictures upscaled")
        self.resize(1100, 740)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        n = len(res.items)
        head = label(f"{n} picture{'s' if n != 1 else ''} upscaled in {fmt_duration(res.seconds)}", "H2")
        lay.addWidget(head)
        if res.failures:
            fail = label("Skipped: " + "; ".join(f"{p.name} ({m.splitlines()[0][:80]})"
                                                 for p, m in res.failures), "Warn", wrap=True)
            lay.addWidget(fail)
        row = QHBoxLayout()
        self.pick = QComboBox()
        for it in res.items:
            self.pick.addItem(f"{it.output.name}   ({it.plan.src_w}×{it.plan.src_h} → "
                              f"{it.plan.out_w}×{it.plan.out_h})")
        self.pick.setVisible(n > 1)
        self.pick.currentIndexChanged.connect(self._show)
        row.addWidget(self.pick, 1)
        self.info = label("", "Muted")
        row.addWidget(self.info)
        lay.addLayout(row)
        self.compare = CompareView()
        lay.addWidget(self.compare, 1)
        lay.addWidget(label("Drag the divider to compare · scroll to zoom in on detail · "
                            "right-drag to pan", "Small"))
        btns = QHBoxLayout()
        b_dir = QPushButton("Open file location")
        b_dir.clicked.connect(lambda: self.done(self.OPEN_FOLDER))
        b_lib = QPushButton("Show in Library")
        b_lib.setObjectName("Primary")
        b_lib.clicked.connect(lambda: self.done(self.SHOW_LIBRARY))
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        btns.addStretch(1)
        for b in (b_dir, close, b_lib):
            btns.addWidget(b)
        lay.addLayout(btns)
        self._show(0)

    @property
    def current(self):
        return self.res.items[max(0, self.pick.currentIndex())]

    def _show(self, i):
        it = self.res.items[max(0, i)]
        self.compare.set_images(str(it.source), str(it.output))
        try:
            size = fmt_size(it.output.stat().st_size)
        except OSError:
            size = ""
        self.info.setText(f"{it.plan.out_w}×{it.plan.out_h} · {size}")


class FrameGrabThread(QThread):
    done = Signal(str, str)

    def __init__(self, tools: Tools, src: Path, src_t: float, out: Path, out_t: float, d: Path):
        super().__init__()
        self.args = (tools, src, src_t, out, out_t, d)

    def run(self):
        tools, src, src_t, out, out_t, d = self.args
        b, a = d / "before.png", d / "after.png"
        ok1 = grab_frame(tools.ffmpeg, src, src_t, b)
        ok2 = grab_frame(tools.ffmpeg, out, out_t, a)
        self.done.emit(str(b) if ok1 else "", str(a) if ok2 else "")


# --------------------------------------------------------------------------- #
# Preview result dialog
# --------------------------------------------------------------------------- #
class PreviewDialog(QDialog):
    def __init__(self, parent, tools: Tools, res: JobResult, src_start: float, workdir: Path):
        super().__init__(parent)
        self.setWindowTitle("Test preview")
        self.resize(1100, 720)
        self.res = res
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        p = res.plan
        head = label(f"Test preview · {p.src_w}×{p.src_h} → {p.out_w}×{p.out_h} · "
                     f"{res.frames} frames in {res.seconds:.0f}s "
                     f"(≈{res.frames / max(res.seconds, 0.01):.2f} fps)", "H2")
        lay.addWidget(head)
        tabs = QTabWidget()
        self.compare = CompareView()
        tabs.addTab(self.compare, "Before / After")
        self.player = VideoPlayer()
        tabs.addTab(self.player, "Play clip")
        lay.addWidget(tabs, 1)
        hint = label("Drag the divider to compare · scroll to zoom in on detail · right-drag to pan",
                     "Small")
        lay.addWidget(hint)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_full = QPushButton("Looks good: upscale the full video")
        self.btn_full.setObjectName("Primary")
        close = QPushButton("Close")
        row.addWidget(close)
        row.addWidget(self.btn_full)
        lay.addLayout(row)
        close.clicked.connect(self.reject)
        self.btn_full.clicked.connect(self.accept)
        self.player.load(res.output, autoplay=False)
        mid = res.frames / 2 / max(res.info.fps_float, 1)
        self._grab = FrameGrabThread(tools, res.info.path, src_start + mid, res.output, mid, workdir)
        self._grab.done.connect(self._on_frames)
        self._grab.start()
        tabs.currentChanged.connect(lambda i: self.player.player.pause() if i == 0 else None)

    def _on_frames(self, before: str, after: str):
        if before and after:
            self.compare.set_images(before, after)

    def done(self, r):
        self.player.release()
        self._grab.wait(5000)
        super().done(r)


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #
class UpscalePage(QWidget):
    job_finished = Signal(object)        # JobResult of a full upscale
    busy_changed = Signal(bool)

    def __init__(self, tools: Tools, settings: Settings):
        super().__init__()
        self.setObjectName("Page")
        self.tools = tools
        self.settings = settings
        self.info: VideoInfo | None = None
        self.source: Path | None = None
        self.mode = "video"
        self.images: list = []
        self.thread: JobThread | None = None
        self.last_cfg: JobConfig | None = None
        self._probe: ProbeThread | None = None
        self.preview_dir = app_data_dir() / "previews"
        shutil.rmtree(self.preview_dir, ignore_errors=True)
        self.preview_dir.mkdir(parents=True, exist_ok=True)
        self._build()
        self._load_settings()
        self._refresh_state()
        if tools.realesrgan:
            self._gpu_thread = GpuThread(tools)
            self._gpu_thread.done.connect(self._on_gpus)
            self._gpu_thread.start()

    # ---- layout --------------------------------------------------------- #
    def _build(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 22)
        root.setSpacing(22)

        # Left: settings (scrollable)
        left_w = QWidget()
        left = QVBoxLayout(left_w)
        left.setContentsMargins(0, 0, 8, 0)
        left.setSpacing(10)
        self.title = label("Upscale a video or pictures", "H1")
        left.addWidget(self.title)
        left.addWidget(label("Everything runs locally on your GPU. Your original file is never modified.",
                             "Muted", wrap=True))

        # Source card
        self.src_card = card()
        self.src_card.setObjectName("DropZone")
        self.src_card.setMinimumHeight(128)
        sc = QHBoxLayout(self.src_card)
        sc.setContentsMargins(14, 14, 14, 14)
        self.src_thumb = ImageView("🎬")
        self.src_thumb.setFixedSize(176, 99)
        sc.addWidget(self.src_thumb)
        info_col = QVBoxLayout()
        self.src_name = label("Drop a video or pictures here, or click Browse", "H2", wrap=True)
        self.src_meta = label("Videos: MP4, MKV, MOV, AVI, WEBM…\nPictures: JPG, PNG, WebP, BMP, TIFF "
                              "(select several at once)", "Muted", wrap=True)
        self.src_warn = label("", "Warn", wrap=True)
        self.src_warn.hide()
        info_col.addWidget(self.src_name)
        info_col.addWidget(self.src_meta)
        info_col.addWidget(self.src_warn)
        info_col.addStretch(1)
        btn_browse = QPushButton("Browse…")
        btn_browse.clicked.connect(self.browse)
        brow = QHBoxLayout()
        brow.addWidget(btn_browse)
        brow.addStretch(1)
        info_col.addLayout(brow)
        sc.addLayout(info_col, 1)
        left.addWidget(self.src_card)

        # Target resolution
        self.target_label = label("Target resolution", "H2")
        left.addWidget(self.target_label)
        self.video_targets = QWidget()
        seg = QHBoxLayout(self.video_targets)
        seg.setContentsMargins(0, 0, 0, 0)
        self.target_group = QButtonGroup(self)
        for name in TARGETS:
            b = QPushButton(name)
            b.setObjectName("Seg")
            b.setCheckable(True)
            b.setProperty("key", name)
            self.target_group.addButton(b)
            seg.addWidget(b)
        self.target_group.buttonClicked.connect(lambda _: self._on_settings_changed())
        left.addWidget(self.video_targets)
        self.image_targets = QWidget()
        iseg = QHBoxLayout(self.image_targets)
        iseg.setContentsMargins(0, 0, 0, 0)
        iseg.setSpacing(6)
        self.img_target_group = QButtonGroup(self)
        for key, txt in IMAGE_TARGETS.items():
            b = QPushButton(txt)
            b.setObjectName("Seg")
            b.setCheckable(True)
            b.setProperty("key", key)
            b.setToolTip(f"Make pictures {txt} larger" if key.endswith("x") else
                         f"Short side becomes {TARGETS[key]} px (aspect ratio kept)")
            self.img_target_group.addButton(b)
            iseg.addWidget(b)
        self.img_target_group.buttonClicked.connect(lambda _: self._on_settings_changed())
        self.image_targets.hide()
        left.addWidget(self.image_targets)

        # Style
        left.addWidget(label("Upscaling style", "H2"))
        self.style_group = QButtonGroup(self)
        self.style_cards: dict[str, QFrame] = {}
        for key, st in STYLES.items():
            f = QFrame()
            f.setObjectName("StyleCard")
            fl = QVBoxLayout(f)
            fl.setContentsMargins(12, 9, 12, 10)
            fl.setSpacing(2)
            rb = QRadioButton(st.title)
            rb.setObjectName("StyleOption")
            rb.setProperty("key", key)
            self.style_group.addButton(rb)
            d = label(st.description, "Small", wrap=True)
            d.setContentsMargins(26, 0, 0, 0)
            fl.addWidget(rb)
            fl.addWidget(d)
            f.mousePressEvent = (lambda e, r=rb: (r.setChecked(True), self._on_settings_changed()))
            self.style_cards[key] = f
            left.addWidget(f)
        self.style_group.buttonClicked.connect(lambda _: self._on_settings_changed())

        # Output
        left.addWidget(label("Output", "H2"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.codec = QComboBox()
        for k, v in CODEC_LABELS.items():
            self.codec.addItem(v, k)
        self.quality = QComboBox()
        for k, v in QUALITY_LABELS.items():
            self.quality.addItem(v, k)
        self.img_fmt = QComboBox()
        for k, (v, _) in IMAGE_FORMATS.items():
            self.img_fmt.addItem(v, k)
        self.img_fmt.hide()
        self.out_dir = QPushButton()
        self.out_dir.setStyleSheet("text-align: left;")
        self.out_dir.setToolTip("Where finished videos and pictures are saved (this folder is your Library)")
        self.out_dir.clicked.connect(self.pick_output_dir)
        grid.addWidget(label("Format", "Muted"), 0, 0)
        grid.addWidget(self.codec, 0, 1)
        grid.addWidget(self.img_fmt, 0, 1)
        self.quality_label = label("Quality", "Muted")
        grid.addWidget(self.quality_label, 1, 0)
        grid.addWidget(self.quality, 1, 1)
        grid.addWidget(label("Save to", "Muted"), 2, 0)
        grid.addWidget(self.out_dir, 2, 1)
        grid.setColumnStretch(1, 1)
        left.addLayout(grid)
        self.codec.currentIndexChanged.connect(lambda _: self._on_settings_changed())
        self.quality.currentIndexChanged.connect(lambda _: self._on_settings_changed())
        self.img_fmt.currentIndexChanged.connect(lambda _: self._on_settings_changed())

        # Advanced
        self.adv_toggle = QToolButton()
        self.adv_toggle.setText("Advanced ▸")
        self.adv_toggle.setStyleSheet("QToolButton { border: none; color: #9096A6; padding: 4px 0; }")
        self.adv_toggle.clicked.connect(self._toggle_adv)
        left.addWidget(self.adv_toggle)
        self.adv = QWidget()
        ag = QGridLayout(self.adv)
        ag.setContentsMargins(0, 0, 0, 0)
        self.gpu = QComboBox()
        self.gpu.addItem("Detecting GPU…", 0)
        self.tile = QComboBox()
        for t, txt in ((0, "Auto"), (512, "512"), (256, "256"), (128, "128 (low VRAM)"), (64, "64 (very low VRAM)")):
            self.tile.addItem(txt, t)
        self.tta = QCheckBox("Extra quality (TTA): slightly cleaner, about 8× slower")
        ag.addWidget(label("GPU", "Muted"), 0, 0)
        ag.addWidget(self.gpu, 0, 1)
        ag.addWidget(label("Tile size", "Muted"), 1, 0)
        ag.addWidget(self.tile, 1, 1)
        ag.addWidget(self.tta, 2, 0, 1, 2)
        ag.setColumnStretch(1, 1)
        self.adv.hide()
        left.addWidget(self.adv)
        for w in (self.gpu, self.tile):
            w.currentIndexChanged.connect(lambda _: self._on_settings_changed())
        self.tta.toggled.connect(lambda _: self._on_settings_changed())
        self.gpu_status = label("", "Small", wrap=True)
        left.addWidget(self.gpu_status)
        left.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(left_w)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(430)
        scroll.setMaximumWidth(520)
        root.addWidget(scroll, 0)

        # Right: live view + actions + progress
        right = QVBoxLayout()
        right.setSpacing(12)
        view_card = card()
        vc = QVBoxLayout(view_card)
        vc.setContentsMargins(12, 12, 12, 12)
        top = QHBoxLayout()
        self.view_title = label("Preview", "H2")
        top.addWidget(self.view_title)
        top.addStretch(1)
        self.plan_label = label("", "Small")
        top.addWidget(self.plan_label)
        vc.addLayout(top)
        self.view = ImageView("Load a video or pictures to get started")
        self.view.setMinimumHeight(300)
        vc.addWidget(self.view, 1)
        right.addWidget(view_card, 1)

        # Test preview row
        prev_card = card()
        self.prev_card = prev_card
        pc = QVBoxLayout(prev_card)
        pc.setContentsMargins(14, 12, 14, 12)
        pc.addWidget(label("Quick test preview", "H2"))
        pc.addWidget(label("Upscale a short clip first to check the style and quality before "
                           "committing to the full video.", "Small", wrap=True))
        prow = QHBoxLayout()
        prow.addWidget(label("Start at", "Muted"))
        self.prev_pos = QSlider(Qt.Horizontal)
        self.prev_pos.setRange(0, 0)
        self.prev_pos.valueChanged.connect(self._on_prev_pos)
        prow.addWidget(self.prev_pos, 1)
        self.prev_time = label("0:00", "Muted")
        self.prev_time.setMinimumWidth(48)
        prow.addWidget(self.prev_time)
        self.prev_len = QComboBox()
        for s in (2, 3, 5, 10):
            self.prev_len.addItem(f"{s} s clip", s)
        prow.addWidget(self.prev_len)
        self.btn_preview = QPushButton("Run test preview")
        self.btn_preview.clicked.connect(self.start_preview)
        prow.addWidget(self.btn_preview)
        pc.addLayout(prow)
        right.addWidget(prev_card)

        # Progress
        self.prog_card = card()
        gc = QVBoxLayout(self.prog_card)
        gc.setContentsMargins(14, 12, 14, 12)
        prog_top = QHBoxLayout()
        self.stage = label("Ready", "H2")
        prog_top.addWidget(self.stage)
        prog_top.addStretch(1)
        self.pct = label("", "H2")
        prog_top.addWidget(self.pct)
        gc.addLayout(prog_top)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        gc.addWidget(self.bar)
        self.stats = label("", "Muted")
        gc.addWidget(self.stats)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(400)
        self.log_box.setFixedHeight(110)
        self.log_box.hide()
        gc.addWidget(self.log_box)
        brow = QHBoxLayout()
        self.btn_log = QPushButton("Show details")
        self.btn_log.clicked.connect(self._toggle_log)
        brow.addWidget(self.btn_log)
        brow.addStretch(1)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("Danger")
        self.btn_cancel.clicked.connect(self.cancel)
        brow.addWidget(self.btn_cancel)
        self.btn_start = QPushButton("Upscale full video")
        self.btn_start.setObjectName("Primary")
        self.btn_start.setMinimumWidth(220)
        self.btn_start.clicked.connect(self.start_full)
        brow.addWidget(self.btn_start)
        gc.addLayout(brow)
        right.addWidget(self.prog_card)
        root.addLayout(right, 1)

    # ---- settings ------------------------------------------------------- #
    def _load_settings(self):
        s = self.settings
        for b in self.target_group.buttons():
            b.setChecked(b.property("key") == s.get("target"))
        if not self.target_group.checkedButton():
            self.target_group.buttons()[-1].setChecked(True)
        for b in self.img_target_group.buttons():
            b.setChecked(b.property("key") == s.get("image_target"))
        if not self.img_target_group.checkedButton():
            self.img_target_group.buttons()[2].setChecked(True)
        self.img_fmt.setCurrentIndex(max(0, self.img_fmt.findData(s.get("image_format"))))
        for b in self.style_group.buttons():
            b.setChecked(b.property("key") == s.get("style"))
        if not self.style_group.checkedButton():
            self.style_group.buttons()[0].setChecked(True)
        self.codec.setCurrentIndex(max(0, self.codec.findData(s.get("codec"))))
        self.quality.setCurrentIndex(max(0, self.quality.findData(s.get("quality"))))
        self.tile.setCurrentIndex(max(0, self.tile.findData(s.get("tile"))))
        self.tta.setChecked(bool(s.get("tta")))
        self.prev_len.setCurrentIndex(max(0, self.prev_len.findData(s.get("preview_seconds"))))
        self._update_out_dir_label()
        self._update_style_cards()

    @property
    def target(self) -> str:
        b = self.target_group.checkedButton()
        return b.property("key") if b else "4K"

    @property
    def image_target(self) -> str:
        b = self.img_target_group.checkedButton()
        return b.property("key") if b else "4x"

    @property
    def style_key(self) -> str:
        b = self.style_group.checkedButton()
        return b.property("key") if b else "live"

    @property
    def output_dir(self) -> Path:
        return Path(self.settings.get("output_dir"))

    def _on_settings_changed(self):
        s = self.settings
        s.data.update({
            "target": self.target, "style": self.style_key,
            "codec": self.codec.currentData(), "quality": self.quality.currentData(),
            "tile": self.tile.currentData(), "tta": self.tta.isChecked(),
            "preview_seconds": self.prev_len.currentData(),
            "image_target": self.image_target, "image_format": self.img_fmt.currentData(),
        })
        if self.gpu.currentData() is not None and self.gpu.isEnabled():
            s.data["gpu_id"] = self.gpu.currentData()
        s.save()
        self._update_style_cards()
        self._update_plan()

    def _update_style_cards(self):
        for k, f in self.style_cards.items():
            f.setProperty("checked", "true" if k == self.style_key else "false")
            f.style().unpolish(f)
            f.style().polish(f)

    def _update_out_dir_label(self):
        p = str(self.output_dir)
        self.out_dir.setText("📁  " + (p if len(p) < 46 else "…" + p[-44:]))

    def pick_output_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Choose where to save upscaled videos and pictures",
                                             str(self.output_dir))
        if d:
            self.settings.set("output_dir", d)
            self._update_out_dir_label()
            win = self.window()
            if hasattr(win, "library_page"):
                win.library_page.refresh()

    def _toggle_adv(self):
        vis = not self.adv.isVisible()
        self.adv.setVisible(vis)
        self.adv_toggle.setText("Advanced ▾" if vis else "Advanced ▸")

    def _toggle_log(self):
        vis = not self.log_box.isVisible()
        self.log_box.setVisible(vis)
        self.btn_log.setText("Hide details" if vis else "Show details")

    def _on_gpus(self, gpus: list, err: str):
        self.gpu.blockSignals(True)
        self.gpu.clear()
        if gpus:
            for gid, name in gpus:
                self.gpu.addItem(f"{gid}: {name}", gid)
            want = self.settings.get("gpu_id")
            idx = self.gpu.findData(want)
            if idx < 0:
                # Prefer a discrete GPU over integrated graphics.
                idx = next((i for i, (_, n) in enumerate(gpus)
                            if any(k in n.lower() for k in ("nvidia", "geforce", "rtx", "radeon rx", "arc"))), 0)
            self.gpu.setCurrentIndex(idx)
            self.gpu_status.setText(f"GPU: {self.gpu.currentText().split(': ', 1)[-1]}")
            self.gpu_status.setObjectName("Small")
        else:
            self.gpu.addItem("No GPU found", 0)
            self.gpu_status.setText("⚠ " + (err.splitlines()[0] if err else "No Vulkan GPU detected."))
            self.gpu_status.setObjectName("Warn")
        self.gpu_status.style().unpolish(self.gpu_status)
        self.gpu_status.style().polish(self.gpu_status)
        self.gpu.blockSignals(False)
        self._on_settings_changed()

    # ---- source ---------------------------------------------------------- #
    def browse(self):
        v = " ".join(f"*{e}" for e in sorted(VIDEO_EXTENSIONS))
        i = " ".join(f"*{e}" for e in sorted(IMAGE_EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(
            self, "Choose a video, or one or more pictures", str(Path.home()),
            f"Videos and pictures ({v} {i});;Videos ({v});;Pictures ({i});;All files (*.*)")
        if files:
            self.load_sources([Path(f) for f in files])

    def load_source(self, path: Path):
        self.load_sources([path])

    def load_sources(self, paths: list[Path]):
        if self.busy:
            QMessageBox.information(self, "Busy", "Please wait for the current job to finish or cancel it.")
            return
        # New source: clear the previous job's result from the progress panel.
        self.stage.setText("Ready")
        self.stats.setText("")
        self.pct.setText("")
        self.bar.setValue(0)
        images = [p for p in paths if is_image(p)]
        videos = [p for p in paths if not is_image(p)]
        if images and videos:
            QMessageBox.information(self, "Videos and pictures",
                                    "Please choose either one video, or one or more pictures, not both.")
            return
        if images:
            self.src_name.setText(images[0].name if len(images) == 1 else f"{len(images)} pictures")
            self.src_meta.setText("Reading pictures…")
            self.src_warn.hide()
            self._img_probe = ImageProbeThread(images)
            self._img_probe.done.connect(self._on_images_probed)
            self._img_probe.start()
            return
        if len(videos) > 1:
            QMessageBox.information(self, "One video at a time",
                                    f"Videos are upscaled one at a time. Loading {videos[0].name}.")
        path = videos[0]
        if not self.tools.ffprobe:
            QMessageBox.warning(self, "Missing FFmpeg", "FFmpeg was not found next to the app.")
            return
        self.src_name.setText(path.name)
        self.src_meta.setText("Reading video…")
        self.src_warn.hide()
        thumb = self.preview_dir / f"src_{int(time.time() * 1000)}.jpg"
        self._probe = ProbeThread(self.tools, path, thumb)
        self._probe.done.connect(lambda info, th, err, p=path: self._on_probed(p, info, th, err))
        self._probe.start()

    def _set_mode(self, mode: str):
        self.mode = mode
        img = mode == "image"
        self.video_targets.setVisible(not img)
        self.image_targets.setVisible(img)
        self.target_label.setText("Target size" if img else "Target resolution")
        self.codec.setVisible(not img)
        self.img_fmt.setVisible(img)
        self.quality.setVisible(not img)
        self.quality_label.setVisible(not img)
        self.prev_card.setVisible(not img)
        self._update_start_text()

    def _update_start_text(self):
        if self.mode == "image":
            n = len(self.images)
            self.btn_start.setText("Upscale picture" if n == 1 else f"Upscale {n} pictures")
        else:
            self.btn_start.setText("Upscale full video")

    def _set_warn(self, text: str, obj: str = "Warn"):
        self.src_warn.setObjectName(obj)
        self.src_warn.style().unpolish(self.src_warn)
        self.src_warn.style().polish(self.src_warn)
        self.src_warn.setText(text)
        self.src_warn.setVisible(bool(text))

    def _on_images_probed(self, ok: list, bad: list):
        if not ok:
            self.images = []
            self.src_meta.setText("")
            self._set_warn("Couldn't read: " + ", ".join(p.name for p, _ in bad), "Error")
            self.src_thumb.clear_image()
            self.view.clear_image()
            self._refresh_state()
            return
        self.source = self.info = None
        self.images = ok
        self._set_mode("image")
        first = ok[0]
        if len(ok) == 1:
            p, w, h, fmt, alpha, size = first
            self.src_name.setText(p.name)
            self.src_meta.setText(f"{w}×{h} ({w * h / 1e6:.1f} MP) · {fmt} · {fmt_size(size)}"
                                  + (" · transparent" if alpha else ""))
        else:
            total = sum(x[5] for x in ok)
            smallest = min(ok, key=lambda x: x[1] * x[2])
            largest = max(ok, key=lambda x: x[1] * x[2])
            self.src_name.setText(f"{len(ok)} pictures")
            self.src_meta.setText(f"{fmt_size(total)} total · from {smallest[1]}×{smallest[2]} "
                                  f"to {largest[1]}×{largest[2]}")
        warns = []
        if bad:
            warns.append("Skipped (unreadable): " + ", ".join(p.name for p, _ in bad))
        self._image_warns = warns
        self.src_thumb.set_image(first[0])
        self.view.set_image(first[0])
        self.view_title.setText("Source" if len(ok) == 1 else f"Source (1 of {len(ok)})")
        self._update_plan()
        self._refresh_state()

    def _on_probed(self, path: Path, info: VideoInfo | None, thumb: str, err: str):
        if info is None:
            self.source = self.info = None
            self.src_name.setText(path.name)
            self.src_meta.setText("")
            self.src_warn.setText(err)
            self.src_warn.setObjectName("Error")
            self.src_warn.style().polish(self.src_warn)
            self.src_warn.show()
            self.src_thumb.clear_image()
            self.view.clear_image()
            self._refresh_state()
            return
        self.source, self.info = path, info
        self.images = []
        self._set_mode("video")
        audio = ", ".join(a.upper() for a in info.audio_codecs) if info.has_audio else "none"
        self.src_meta.setText(
            f"{info.width}×{info.height} ({info.resolution_label}) · {info.fps_float:.3g} fps · "
            f"{fmt_duration(info.duration)} · {fmt_size(info.size_bytes)}\n"
            f"Video: {info.vcodec.upper()} · Audio: {audio}")
        warns = []
        if min(info.width, info.height) >= 2160:
            warns.append("This video is already 4K or larger.")
        if info.interlaced:
            warns.append("Interlaced video detected: it will be deinterlaced automatically.")
        if "10" in info.pix_fmt or "12" in info.pix_fmt:
            warns.append("High bit-depth / HDR source: output will be 8-bit SDR.")
        self.src_warn.setObjectName("Warn")
        self.src_warn.style().polish(self.src_warn)
        self.src_warn.setText("\n".join(warns))
        self.src_warn.setVisible(bool(warns))
        if thumb:
            self.src_thumb.set_image(thumb)
            self.view.set_image(thumb)
            self.view_title.setText("Source")
        self.prev_pos.blockSignals(True)
        self.prev_pos.setRange(0, max(0, int(info.duration) - 1))
        self.prev_pos.setValue(int(thumbnail_time(info.duration)))
        self.prev_pos.blockSignals(False)
        self._on_prev_pos(self.prev_pos.value())
        self._update_plan()
        self._refresh_state()

    def _on_prev_pos(self, v):
        self.prev_time.setText(fmt_duration(v))

    def _update_plan(self):
        if self.mode == "image":
            self._update_image_plan()
            return
        if not self.info:
            self.plan_label.setText("")
            return
        plan = make_plan(self.info, self.target, STYLES[self.style_key])
        self.plan_label.setText(f"{plan.src_w}×{plan.src_h}  →  AI ×{plan.model_scale}  →  "
                                f"{plan.out_w}×{plan.out_h}")
        if min(self.info.width, self.info.height) * 2 >= min(plan.out_w, plan.out_h) * 1.4 and \
                plan.model_scale == 4:
            self.plan_label.setToolTip("Large source + a ×4 model: this will be slow. "
                                       "'Animation / 3D' supports ×2 and is much faster.")
        else:
            self.plan_label.setToolTip("")

    def _update_image_plan(self):
        if not self.images:
            self.plan_label.setText("")
            return
        style = STYLES[self.style_key]
        _, w, h, *_ = self.images[0]
        plan = make_plan_dims(w, h, self.image_target, style, even=False)
        more = f"   (first of {len(self.images)})" if len(self.images) > 1 else ""
        self.plan_label.setText(f"{w}×{h}  →  AI ×{plan.model_scale}  →  {plan.out_w}×{plan.out_h}{more}")
        warns = list(getattr(self, "_image_warns", []))
        if not self.image_target.endswith("x"):
            shrink = [x for x in self.images
                      if make_plan_dims(x[1], x[2], self.image_target, style, even=False).out_w < x[1]]
            if shrink:
                warns.append(f"{len(shrink)} picture{'s are' if len(shrink) > 1 else ' is'} already larger "
                             f"than {self.image_target} and will come out smaller. Use 2×/3×/4× to enlarge.")
        too_big = [x for x in self.images
                   if make_plan_dims(x[1], x[2], self.image_target, style, even=False).out_w *
                   make_plan_dims(x[1], x[2], self.image_target, style, even=False).out_h > 400e6]
        if too_big:
            warns.append(f"{len(too_big)} picture(s) would exceed 400 megapixels and will be skipped. "
                         "Choose a smaller size.")
        self._set_warn("\n".join(warns))

    # ---- running ---------------------------------------------------------- #
    @property
    def busy(self) -> bool:
        return self.thread is not None and self.thread.isRunning()

    def _refresh_state(self):
        has_src = (self.info is not None) if self.mode == "video" else bool(self.images)
        ready = has_src and self.tools.ok and not self.busy
        self.btn_start.setEnabled(ready)
        self.btn_preview.setEnabled(ready and self.mode == "video")
        self.btn_cancel.setVisible(self.busy)
        for w in (self.src_card, self.codec, self.quality, self.img_fmt, self.adv, self.out_dir,
                  self.prev_pos, self.prev_len):
            w.setEnabled(not self.busy)
        for b in (self.target_group.buttons() + self.img_target_group.buttons() +
                  self.style_group.buttons()):
            b.setEnabled(not self.busy)
        self._update_start_text()

    def _config(self, preview: bool) -> JobConfig:
        assert self.source is not None
        if preview:
            out = self.preview_dir / f"preview_{int(time.time())}.mp4"
            start, length = float(self.prev_pos.value()), float(self.prev_len.currentData())
        else:
            out = self.output_dir / default_output_name(self.source, self.target, self.style_key)
            start = length = None
        return JobConfig(
            source=self.source, output=out, target=self.target, style=self.style_key,
            codec=self.codec.currentData(), quality=self.quality.currentData(),
            gpu_id=int(self.gpu.currentData() or 0), tta=self.tta.isChecked(),
            tile=int(self.tile.currentData() or 0), start=start, length=length,
            work_dir=Path(self.settings.get("work_dir")))

    def start_preview(self):
        self._start(preview=True)

    def start_full(self):
        if self.mode == "image":
            self._start(preview=False)
            return
        if self.info and shutil.disk_usage(self._existing_parent(self.output_dir)).free < 2 * 1024 ** 3:
            if QMessageBox.question(self, "Low disk space",
                                    "Less than 2 GB is free where the video will be saved. Continue anyway?") \
                    != QMessageBox.Yes:
                return
        self._start(preview=False)

    @staticmethod
    def _existing_parent(p: Path) -> Path:
        while not p.exists() and p.parent != p:
            p = p.parent
        return p

    def _start(self, preview: bool):
        if self.busy or (self.mode == "video" and not self.info) or (self.mode == "image" and not self.images):
            return
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "Output folder", f"Can't create the output folder:\n{e}")
            return
        if preview:
            for f in self.preview_dir.glob("preview_*"):
                try:
                    f.unlink()
                except OSError:
                    pass
        if self.mode == "image":
            cfg = ImageJobConfig(
                sources=[x[0] for x in self.images], output_dir=self.output_dir,
                target=self.image_target, style=self.style_key, fmt=self.img_fmt.currentData(),
                gpu_id=int(self.gpu.currentData() or 0), tta=self.tta.isChecked(),
                tile=int(self.tile.currentData() or 0), work_dir=Path(self.settings.get("work_dir")))
            preview = False
        else:
            cfg = self._config(preview)
        self.last_cfg = cfg
        self.thread = JobThread(cfg, self.tools, preview)
        self.thread.progress.connect(self._on_progress)
        self.thread.log.connect(self.log_box.appendPlainText)
        self.thread.frame.connect(self._on_frame)
        self.thread.succeeded.connect(self._on_done)
        self.thread.failed.connect(self._on_failed)
        self.thread.was_cancelled.connect(self._on_cancelled)
        self.thread.finished.connect(self._on_thread_finished)
        self.log_box.clear()
        self.bar.setValue(0)
        self.pct.setText("0%")
        self.stage.setText("Test preview: starting…" if preview else "Starting…")
        self.stats.setText("")
        self._started = time.monotonic()
        self.thread.start()
        self._refresh_state()
        self.busy_changed.emit(True)

    def cancel(self):
        if self.busy:
            self.stage.setText("Cancelling…")
            self.btn_cancel.setEnabled(False)
            self.thread.cancel()

    def _on_progress(self, p):
        prefix = "Test preview: " if self.thread and self.thread.preview else ""
        self.stage.setText(prefix + p.stage)
        if p.total:
            frac = p.fraction
            self.bar.setValue(int(frac * 1000))
            self.pct.setText(f"{frac * 100:.0f}%")
            parts = [p.message] if p.kind == "image" else [f"Frame {p.done:,} / {p.total:,}"]
            if p.fps:
                parts.append(f"{p.fps:.2f} fps")
            parts.append(f"Elapsed {fmt_duration(p.elapsed)}")
            if p.eta is not None:
                parts.append(f"About {fmt_duration(p.eta)} left")
            self.stats.setText("  ·  ".join(parts))
        win = self.window()
        if hasattr(win, "set_progress_title"):
            win.set_progress_title(p.fraction if p.total else None)

    def _on_frame(self, path: str):
        self.view.set_image(path)
        self.view_title.setText("Latest result" if self.thread and self.thread.is_image
                                else "Live: latest upscaled frame")

    def _on_done(self, res):
        self.bar.setValue(1000)
        self.pct.setText("100%")
        if isinstance(res, ImageBatchResult):
            n = len(res.items)
            self.stage.setText("Finished ✔")
            extra = f" · {len(res.failures)} skipped" if res.failures else ""
            self.stats.setText(f"Saved {n} picture{'s' if n != 1 else ''}{extra} · "
                               f"took {fmt_duration(res.seconds)}")
            self.job_finished.emit(res)
            return
        audio = {"copy": "original audio kept", "aac": "audio converted to AAC",
                 "none": "no audio"}[res.audio_mode]
        if self.thread.preview:
            self.stage.setText("Test preview ready")
            self.stats.setText(f"{res.frames} frames in {fmt_duration(res.seconds)} · {audio}")
            dlg = PreviewDialog(self, self.tools, res, float(self.thread.cfg.start or 0), self.preview_dir)
            QApplication.alert(self.window())
            if dlg.exec() == QDialog.Accepted:
                if self.busy:   # thread still winding down: start once it has finished
                    self._start_full_after = True
                else:
                    QTimer.singleShot(0, self.start_full)
        else:
            self.stage.setText("Finished ✔")
            self.stats.setText(f"Saved {res.output.name} · {res.plan.out_w}×{res.plan.out_h} · "
                               f"{fmt_size(res.output.stat().st_size)} · {audio} · took {fmt_duration(res.seconds)}")
            self.job_finished.emit(res)

    def _on_failed(self, msg: str):
        self.stage.setText("Failed")
        self.stats.setText(msg.splitlines()[0] if msg else "")
        self.log_box.appendPlainText("\nERROR: " + msg)
        try:
            (app_data_dir() / "last_error.log").write_text(self.log_box.toPlainText(), encoding="utf-8")
        except OSError:
            pass
        QMessageBox.critical(self, "Upscaling failed", msg[:1500])

    def _on_cancelled(self):
        self.stage.setText("Cancelled: temporary files removed")
        self.stats.setText("")
        self.bar.setValue(0)
        self.pct.setText("")

    def _on_thread_finished(self):
        self.btn_cancel.setEnabled(True)
        self.thread = None
        self._refresh_state()
        self.busy_changed.emit(False)
        win = self.window()
        if hasattr(win, "set_progress_title"):
            win.set_progress_title(None)
        if getattr(self, "_start_full_after", False):
            self._start_full_after = False
            self.start_full()

    def shutdown(self, timeout_ms: int = 15000):
        if self.busy:
            self.thread.cancel()
            self.thread.wait(timeout_ms)
