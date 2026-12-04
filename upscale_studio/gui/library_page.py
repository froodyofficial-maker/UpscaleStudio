"""The 'Library' page: grid of finished videos with playback and file actions."""
from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (QFile, QFileSystemWatcher, QObject, QRectF, QRunnable, QSize, Qt, QThreadPool,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPixmap,
                           QStandardItem, QStandardItemModel)
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QInputDialog, QStackedWidget,
                               QLineEdit, QListView, QMenu, QMessageBox, QPushButton, QSplitter,
                               QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from ..engine import STYLES
from ..library import Entry, Library
from ..media import fmt_duration, fmt_size, resolution_label
from ..paths import IS_WINDOWS
from ..settings import Settings
from . import style
from .widgets import ImageView, VideoPlayer, card, label

ROLE_ENTRY = Qt.UserRole + 1
ROLE_PIX = Qt.UserRole + 2
CARD_W, THUMB_H, CARD_H = 248, 140, 228


# --------------------------------------------------------------------------- #
# Background metadata / thumbnail loading
# --------------------------------------------------------------------------- #
class _Signals(QObject):
    ready = Signal(object)


class _EnrichTask(QRunnable):
    def __init__(self, lib: Library, entry: Entry, sig: _Signals):
        super().__init__()
        self.lib, self.entry, self.sig = lib, entry, sig

    def run(self):
        try:
            self.sig.ready.emit(self.lib.enrich(self.entry))
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- #
# Card painter
# --------------------------------------------------------------------------- #
class CardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(CARD_W, CARD_H)

    def paint(self, p: QPainter, option, index):
        e: Entry = index.data(ROLE_ENTRY)
        pix: QPixmap | None = index.data(ROLE_PIX)
        r = QRectF(option.rect).adjusted(6, 6, -6, -6)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.fillPath(path, QColor(style.PANEL_2 if hover or selected else style.PANEL))
        p.setPen(QColor(style.ACCENT if selected else style.BORDER))
        p.drawPath(path)

        # thumbnail (cover crop, rounded top corners)
        tr = QRectF(r.x(), r.y(), r.width(), THUMB_H)
        clip = QPainterPath()
        clip.addRoundedRect(r.adjusted(1, 1, -1, -1), 11, 11)
        p.save()
        p.setClipPath(clip)
        p.setClipRect(tr, Qt.IntersectClip)
        p.fillRect(tr, QColor("#000"))
        if pix and not pix.isNull():
            scale = max(tr.width() / pix.width(), tr.height() / pix.height())
            w, h = pix.width() * scale, pix.height() * scale
            p.drawPixmap(QRectF(tr.center().x() - w / 2, tr.center().y() - h / 2, w, h), pix,
                         QRectF(pix.rect()))
        else:
            p.setPen(QColor(style.MUTED))
            p.drawText(tr, Qt.AlignCenter, "Loading…" if not e.probed else "🎬")
        p.restore()

        f = QFont(option.font)
        # resolution badge
        if e.width:
            f.setBold(True)
            f.setPointSizeF(8.5)
            p.setFont(f)
            txt = (f"{e.width * e.height / 1e6:.1f} MP" if e.kind == "image"
                   else resolution_label(e.width, e.height))
            self._badge(p, tr.x() + 8, tr.y() + 8, txt, QColor(style.ACCENT))
        if e.duration or e.kind == "image":
            f.setBold(False)
            f.setPointSizeF(8.5)
            p.setFont(f)
            txt = "Picture" if e.kind == "image" else fmt_duration(e.duration)
            w = p.fontMetrics().horizontalAdvance(txt) + 12
            self._badge(p, tr.right() - w - 8, tr.bottom() - 26, txt, QColor(0, 0, 0, 170))

        # text
        x, y, w = r.x() + 12, tr.bottom() + 8, r.width() - 24
        f.setBold(True)
        f.setPointSizeF(10)
        p.setFont(f)
        p.setPen(QColor(style.TEXT))
        name = p.fontMetrics().elidedText(e.name, Qt.ElideMiddle, int(w))
        p.drawText(QRectF(x, y, w, 20), Qt.AlignLeft | Qt.AlignVCenter, name)
        f.setBold(False)
        f.setPointSizeF(8.8)
        p.setFont(f)
        p.setPen(QColor(style.MUTED))
        res = f"{e.width}×{e.height}" if e.width else "…"
        p.drawText(QRectF(x, y + 22, w, 18), Qt.AlignLeft | Qt.AlignVCenter, f"{res}  ·  {fmt_size(e.size)}")
        p.drawText(QRectF(x, y + 40, w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   datetime.fromtimestamp(e.date).strftime("%b %d, %Y  %H:%M"))
        p.restore()

    @staticmethod
    def _badge(p: QPainter, x: float, y: float, text: str, bg: QColor):
        fm = p.fontMetrics()
        rect = QRectF(x, y, fm.horizontalAdvance(text) + 12, fm.height() + 4)
        path = QPainterPath()
        path.addRoundedRect(rect, 5, 5)
        p.fillPath(path, bg)
        p.setPen(QColor("white"))
        p.drawText(rect, Qt.AlignCenter, text)


# --------------------------------------------------------------------------- #
# Page
# --------------------------------------------------------------------------- #
class LibraryPage(QWidget):
    def __init__(self, library: Library, settings: Settings):
        super().__init__()
        self.setObjectName("Page")
        self.lib = library
        self.settings = settings
        self.entries: dict[str, Entry] = {}
        self.pixcache: dict[str, QPixmap] = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.sig = _Signals()
        self.sig.ready.connect(self._on_enriched)
        self._pending: set[str] = set()
        self.current: Entry | None = None
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _: self._debounce.start())
        self._debounce = QTimer(self, singleShot=True, interval=800)
        self._debounce.timeout.connect(self.refresh)
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 22)
        root.setSpacing(12)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.addWidget(label("Library", "H1"))
        self.summary = label("", "Muted")
        col.addWidget(self.summary)
        head.addLayout(col)
        head.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍  Search")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(lambda _: self._populate())
        self.kind_filter = QComboBox()
        for k, v in (("all", "Videos & pictures"), ("video", "Videos"), ("image", "Pictures")):
            self.kind_filter.addItem(v, k)
        self.kind_filter.setCurrentIndex(max(0, self.kind_filter.findData(self.settings.get("library_filter"))))
        self.kind_filter.currentIndexChanged.connect(self._on_filter)
        self.sort = QComboBox()
        for k, v in (("newest", "Newest first"), ("oldest", "Oldest first"), ("name", "Name"),
                     ("size", "Largest first"), ("res", "Resolution")):
            self.sort.addItem(v, k)
        self.sort.setCurrentIndex(max(0, self.sort.findData(self.settings.get("library_sort"))))
        self.sort.currentIndexChanged.connect(self._on_sort)
        btn_folder = QPushButton("Open folder")
        btn_folder.clicked.connect(lambda: open_in_explorer(Path(self.settings.get("output_dir")), select=False))
        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self.refresh)
        for w in (self.search, self.kind_filter, self.sort, btn_folder, btn_refresh):
            head.addWidget(w)
        root.addLayout(head)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        # grid
        grid_wrap = QWidget()
        gl = QVBoxLayout(grid_wrap)
        gl.setContentsMargins(0, 0, 0, 0)
        self.model = QStandardItemModel(self)
        self.view = QListView()
        self.view.setObjectName("Grid")
        self.view.setModel(self.model)
        self.view.setItemDelegate(CardDelegate(self.view))
        self.view.setViewMode(QListView.IconMode)
        self.view.setResizeMode(QListView.Adjust)
        self.view.setMovement(QListView.Static)
        self.view.setUniformItemSizes(True)
        self.view.setGridSize(QSize(CARD_W + 4, CARD_H + 4))
        self.view.setSpacing(0)
        self.view.setMouseTracking(True)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._context_menu)
        self.view.selectionModel().currentChanged.connect(lambda cur, _: self._select(cur))
        self.view.doubleClicked.connect(lambda idx: self._play(idx))
        gl.addWidget(self.view)
        self.empty = label("Nothing here yet.\nFinished videos and pictures will appear here.", "Muted")
        self.empty.setAlignment(Qt.AlignCenter)
        gl.addWidget(self.empty)
        split.addWidget(grid_wrap)

        # detail panel
        panel = card()
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(14, 14, 14, 14)
        pl.setSpacing(8)
        self.player = VideoPlayer()
        self.player.setMinimumHeight(260)
        self.image_view = ImageView("")
        self.image_view.setToolTip("Double-click to open in your default picture viewer")
        self.image_view.mouseDoubleClickEvent = lambda _e: self.current and QDesktopServices.openUrl(
            QUrl.fromLocalFile(self.current.path))
        self.preview_stack = QStackedWidget()
        self.preview_stack.addWidget(self.player)
        self.preview_stack.addWidget(self.image_view)
        pl.addWidget(self.preview_stack, 1)
        self.d_name = label("Select a video", "H2", wrap=True)
        self.d_meta = label("", "Muted", wrap=True)
        self.d_meta.setTextInteractionFlags(Qt.TextSelectableByMouse)
        pl.addWidget(self.d_name)
        pl.addWidget(self.d_meta)
        row = QHBoxLayout()
        self.b_open = QPushButton("Open file location")
        self.b_open.clicked.connect(lambda: self.current and open_in_explorer(Path(self.current.path)))
        self.b_rename = QPushButton("Rename")
        self.b_rename.clicked.connect(self.rename_current)
        self.b_delete = QPushButton("Delete")
        self.b_delete.setObjectName("Danger")
        self.b_delete.clicked.connect(self.delete_current)
        for b in (self.b_open, self.b_rename, self.b_delete):
            row.addWidget(b)
        pl.addLayout(row)
        panel.setMinimumWidth(380)
        split.addWidget(panel)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        root.addWidget(split, 1)
        self._set_detail(None)

    # ---- data ------------------------------------------------------------- #
    def refresh(self, select: str | None = None):
        folder = Path(self.settings.get("output_dir"))
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        if folder.is_dir():
            self.watcher.addPath(str(folder))
        keep = select or (self.current.path if self.current else None)
        self.entries = {e.path: e for e in self.lib.scan(folder)}
        self._populate(keep)
        for e in self.entries.values():
            if not e.probed and e.path not in self._pending:
                self._pending.add(e.path)
                self.pool.start(_EnrichTask(self.lib, e, self.sig))

    def _on_enriched(self, e: Entry):
        self._pending.discard(e.path)
        if e.path not in self.entries:
            return
        self.entries[e.path] = e
        for row in range(self.model.rowCount()):
            it = self.model.item(row)
            if it.data(ROLE_ENTRY).path == e.path:
                it.setData(e, ROLE_ENTRY)
                it.setData(self._pix(e), ROLE_PIX)
                break
        if self.current and self.current.path == e.path:
            self._set_detail(e, load_player=False)
        self._update_summary()

    def _pix(self, e: Entry) -> QPixmap | None:
        if not e.thumb:
            return None
        if e.thumb not in self.pixcache:
            pix = QPixmap(e.thumb)
            if not pix.isNull():
                self.pixcache[e.thumb] = pix
        return self.pixcache.get(e.thumb)

    def _on_filter(self):
        self.settings.set("library_filter", self.kind_filter.currentData())
        self._populate()

    def _on_sort(self):
        self.settings.set("library_sort", self.sort.currentData())
        self._populate()

    def _populate(self, select: str | None = None):
        select = select or (self.current.path if self.current else None)
        q = self.search.text().strip().lower()
        kind = self.kind_filter.currentData()
        items = [e for e in self.entries.values() if q in e.name.lower()
                 and (kind == "all" or e.kind == kind)]
        key = self.sort.currentData()
        if key == "oldest":
            items.sort(key=lambda e: e.date)
        elif key == "name":
            items.sort(key=lambda e: e.name.lower())
        elif key == "size":
            items.sort(key=lambda e: -e.size)
        elif key == "res":
            items.sort(key=lambda e: -(e.width * e.height))
        else:
            items.sort(key=lambda e: -e.date)
        self.view.selectionModel().blockSignals(True)
        self.model.clear()
        sel_index = None
        for e in items:
            it = QStandardItem()
            it.setEditable(False)
            it.setData(e, ROLE_ENTRY)
            it.setData(self._pix(e), ROLE_PIX)
            it.setToolTip(e.path)
            self.model.appendRow(it)
            if e.path == select:
                sel_index = it.index()
        self.view.selectionModel().blockSignals(False)
        has = bool(self.entries)
        self.view.setVisible(has)
        self.empty.setVisible(not has)
        if sel_index is not None:
            self.view.setCurrentIndex(sel_index)
            self.view.scrollTo(sel_index)
        elif self.current and self.current.path not in self.entries:
            self._set_detail(None)
        self._update_summary()

    def _update_summary(self):
        nv = sum(1 for e in self.entries.values() if e.kind == "video")
        ni = len(self.entries) - nv
        total = sum(e.size for e in self.entries.values())
        self.summary.setText(f"{nv} video{'s' if nv != 1 else ''} · {ni} picture{'s' if ni != 1 else ''} · "
                             f"{fmt_size(total)} · {self.settings.get('output_dir')}")

    # ---- selection / detail ---------------------------------------------- #
    def _select(self, idx):
        if not idx.isValid():
            return
        e = idx.data(ROLE_ENTRY)
        if self.current and self.current.path == e.path:
            return
        self._set_detail(e)

    def _set_detail(self, e: Entry | None, load_player: bool = True):
        self.current = e
        for b in (self.b_open, self.b_rename, self.b_delete):
            b.setEnabled(e is not None)
        if e is None:
            self.player.release()
            self.image_view.clear_image()
            self.d_name.setText("Select a video or picture")
            self.d_meta.setText("Double-click a video to play it, or a picture to open it full size.")
            return
        self.d_name.setText(e.name)
        lines = []
        date = datetime.fromtimestamp(e.date).strftime('%b %d, %Y %H:%M')
        if e.kind == "image":
            if e.width:
                lines.append(f"{e.width}×{e.height} ({e.width * e.height / 1e6:.1f} MP) · {e.fmt}")
            lines.append(f"{fmt_size(e.size)} · {date}")
        else:
            if e.width:
                lines.append(f"{e.width}×{e.height} ({resolution_label(e.width, e.height)}) · "
                             f"{e.fps:.3g} fps · {e.vcodec.upper()}")
            lines.append(f"{fmt_size(e.size)} · {fmt_duration(e.duration)} · {date}")
        if e.style or e.source:
            st = STYLES.get(e.style)
            lines.append(f"Made from {Path(e.source).name} · {e.target} · {st.title if st else e.style}")
        lines.append(e.path)
        self.d_meta.setText("\n".join(lines))
        if load_player:
            if e.kind == "image":
                self.player.release()
                self.preview_stack.setCurrentWidget(self.image_view)
                self.image_view.set_image(e.path)
            else:
                self.image_view.clear_image()
                self.preview_stack.setCurrentWidget(self.player)
                self.player.load(e.path)

    def _play(self, idx):
        if idx.isValid():
            e = idx.data(ROLE_ENTRY)
            if not self.current or self.current.path != e.path:
                self._set_detail(e)
            if e.kind == "image":
                QDesktopServices.openUrl(QUrl.fromLocalFile(e.path))
            else:
                self.player.player.play()

    def _context_menu(self, pos):
        idx = self.view.indexAt(pos)
        if not idx.isValid():
            return
        self.view.setCurrentIndex(idx)
        m = QMenu(self)
        is_img = idx.data(ROLE_ENTRY).kind == "image"
        m.addAction("Open full size" if is_img else "Play", lambda: self._play(idx))
        m.addAction("Open file location", lambda: open_in_explorer(Path(self.current.path)))
        m.addAction("Open in default app",
                    lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.current.path)))
        m.addSeparator()
        m.addAction("Rename…", self.rename_current)
        m.addAction("Delete…", self.delete_current)
        m.exec(self.view.viewport().mapToGlobal(pos))

    # ---- actions -------------------------------------------------------- #
    def rename_current(self):
        e = self.current
        if not e:
            return
        stem = Path(e.name).stem
        text, ok = QInputDialog.getText(self, "Rename", "New name:", QLineEdit.Normal, stem)
        if not ok or not text.strip() or text.strip() == stem:
            return
        self.player.release()
        self.image_view.clear_image()
        try:
            new = self.lib.rename(e, text)
        except (ValueError, FileExistsError, OSError) as err:
            QMessageBox.warning(self, "Rename", str(err))
            self.current = None
            self._set_detail(e)
            return
        self.current = None
        self.refresh(select=str(new))

    def delete_current(self):
        e = self.current
        if not e:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Delete")
        box.setText(f'Delete "{e.name}"?')
        box.setInformativeText(f"{fmt_size(e.size)}. It will be moved to the Recycle Bin.")
        btn_del = box.addButton("Delete", QMessageBox.DestructiveRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not btn_del:
            return
        self.player.release()
        self.image_view.clear_image()
        ok = QFile.moveToTrash(e.path)
        if not ok:
            if QMessageBox.question(self, "Delete", "Couldn't move it to the Recycle Bin. "
                                                    "Delete permanently?") != QMessageBox.Yes:
                return
            try:
                os.remove(e.path)
            except OSError as err:
                QMessageBox.warning(self, "Delete", str(err))
                return
        self.lib.forget(e.path)
        self.current = None
        self.refresh()
        self._set_detail(None)

    def on_new_video(self, path: Path):
        self.refresh(select=str(path))

    def shutdown(self):
        self.player.release()
        self.image_view.clear_image()
        self.pool.clear()
        self.pool.waitForDone(3000)


def open_in_explorer(path: Path, select: bool = True):
    if IS_WINDOWS:
        if select and path.is_file():
            subprocess.Popen(f'explorer /select,"{path}"')
        else:
            target = path if path.is_dir() else path.parent
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))  # noqa: S606
    else:
        target = path.parent if path.is_file() else path
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
