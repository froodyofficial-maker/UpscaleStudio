"""Main window: sidebar navigation + Upscale and Library pages."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QMainWindow, QMessageBox,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..library import Library
from ..image_engine import ImageBatchResult
from ..media import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from ..paths import Tools
from ..settings import Settings
from .library_page import LibraryPage, open_in_explorer
from .upscale_page import UpscalePage
from .widgets import label


class MainWindow(QMainWindow):
    def __init__(self, tools: Tools, settings: Settings):
        super().__init__()
        self.tools = tools
        self.settings = settings
        self.setWindowTitle(APP_NAME)
        self.resize(1360, 860)
        self.setMinimumSize(1100, 700)
        self.setAcceptDrops(True)

        self.library = Library(tools)
        self.upscale_page = UpscalePage(tools, settings)
        self.library_page = LibraryPage(self.library, settings)

        central = QWidget()
        h = QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(210)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        sl.addWidget(label("◆ " + APP_NAME, "Brand"))
        sl.addWidget(label("Offline AI upscaler for videos and pictures", "BrandSub", wrap=True))
        self.nav = QButtonGroup(self)
        self.btn_up = QPushButton("⬆   Upscale")
        self.btn_lib = QPushButton("▦   Library")
        for i, b in enumerate((self.btn_up, self.btn_lib)):
            b.setObjectName("Nav")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.nav.addButton(b, i)
            sl.addWidget(b)
        self.btn_up.setChecked(True)
        sl.addStretch(1)
        self.side_status = label("", "SideFoot", wrap=True)
        sl.addWidget(self.side_status)
        sl.addWidget(label(f"v{__version__} · 100% offline\nReal-ESRGAN · FFmpeg", "SideFoot"))
        h.addWidget(side)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.upscale_page)
        self.stack.addWidget(self.library_page)
        h.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.nav.idClicked.connect(self.go)
        self.upscale_page.job_finished.connect(self._on_job_finished)
        self.upscale_page.busy_changed.connect(
            lambda b: self.side_status.setText("● Working…" if b else ""))

        geo = settings.get("window_geometry")
        if geo:
            try:
                self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
            except Exception:  # noqa: BLE001
                pass
        self.library_page.refresh()

        if not tools.ok:
            QMessageBox.critical(
                self, "Missing components",
                "These bundled components were not found:\n\n  • " + "\n  • ".join(tools.missing) +
                "\n\nThe 'tools' folder must sit next to UpscaleStudio.exe. "
                "Re-extract the app or re-run the build script.")

    def go(self, i: int):
        self.stack.setCurrentIndex(i)
        self.nav.button(i).setChecked(True)
        if i == 0:
            self.library_page.player.player.pause()

    def set_progress_title(self, frac: float | None):
        self.setWindowTitle(APP_NAME if frac is None else f"{frac * 100:.0f}% · {APP_NAME}")

    def _on_job_finished(self, res):
        if isinstance(res, ImageBatchResult):
            self._on_images_finished(res)
            return
        cfg = self.upscale_page.last_cfg
        self.library.register(res.output, source=str(res.info.path),
                              style=cfg.style if cfg else "", target=cfg.target if cfg else "")
        self.library_page.on_new_video(res.output)
        from PySide6.QtWidgets import QApplication
        QApplication.alert(self)
        box = QMessageBox(self)
        box.setWindowTitle("Upscale complete")
        box.setIcon(QMessageBox.Information)
        box.setText(f"{res.output.name} is ready.")
        box.setInformativeText(f"{res.plan.out_w}×{res.plan.out_h} · saved to {res.output.parent}")
        b_lib = box.addButton("Show in Library", QMessageBox.AcceptRole)
        b_dir = box.addButton("Open file location", QMessageBox.ActionRole)
        box.addButton("Close", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is b_lib:
            self.go(1)
        elif box.clickedButton() is b_dir:
            open_in_explorer(res.output)

    def _on_images_finished(self, res: ImageBatchResult):
        from PySide6.QtWidgets import QApplication
        from .upscale_page import ImageResultDialog
        cfg = self.upscale_page.last_cfg
        for it in res.items:
            self.library.register(it.output, source=str(it.source),
                                  style=cfg.style if cfg else "", target=cfg.target if cfg else "")
        self.library_page.on_new_video(res.items[-1].output)
        QApplication.alert(self)
        dlg = ImageResultDialog(self, res)
        r = dlg.exec()
        if r == ImageResultDialog.SHOW_LIBRARY:
            self.library_page.on_new_video(dlg.current.output)
            self.go(1)
        elif r == ImageResultDialog.OPEN_FOLDER:
            open_in_explorer(dlg.current.output)

    # drag & drop a video or pictures anywhere on the window
    def dragEnterEvent(self, e):
        if self._dropped_files(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = self._dropped_files(e)
        if files:
            self.go(0)
            self.upscale_page.load_sources(files)

    @staticmethod
    def _dropped_files(e) -> list[Path]:
        md = e.mimeData()
        out = []
        if md.hasUrls():
            for u in md.urls():
                if u.isLocalFile():
                    p = Path(u.toLocalFile())
                    if p.suffix.lower() in VIDEO_EXTENSIONS | IMAGE_EXTENSIONS:
                        out.append(p)
        return out

    def closeEvent(self, e):
        if self.upscale_page.busy:
            r = QMessageBox.question(self, "Upscale in progress",
                                     "A video is still being upscaled. Cancel it and quit?")
            if r != QMessageBox.Yes:
                e.ignore()
                return
        self.settings.set("window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        self.upscale_page.shutdown()
        self.library_page.shutdown()
        super().closeEvent(e)
