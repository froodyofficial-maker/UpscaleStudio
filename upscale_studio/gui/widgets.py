"""Reusable widgets: video player, before/after comparison, helpers."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QImageReader, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
                               QStyle, QVBoxLayout, QWidget)

from ..media import fmt_duration
from . import style


def label(text: str = "", obj: str | None = None, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if obj:
        lb.setObjectName(obj)
    lb.setWordWrap(wrap)
    return lb


def load_pixmap(path, max_pixels: float = 40e6) -> QPixmap:
    """Load an image upright (EXIF rotation) and, if huge, scaled down to max_pixels."""
    QImageReader.setAllocationLimit(0)
    r = QImageReader(str(path))
    r.setAutoTransform(True)
    size = r.size()
    if size.isValid() and size.width() * size.height() > max_pixels:
        k = (max_pixels / (size.width() * size.height())) ** 0.5
        r.setScaledSize(QSize(max(1, int(size.width() * k)), max(1, int(size.height() * k))))
    img = r.read()
    return QPixmap.fromImage(img) if not img.isNull() else QPixmap()


def card() -> QFrame:
    f = QFrame()
    f.setObjectName("Card")
    return f


class ImageView(QLabel):
    """Shows a pixmap scaled to fit, keeping aspect ratio."""

    def __init__(self, placeholder: str = ""):
        super().__init__()
        self.setObjectName("Thumb")
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(160, 90)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._pix: QPixmap | None = None
        self._placeholder = placeholder
        self.setText(placeholder)
        self.setStyleSheet(f"color: {style.MUTED};")

    def set_image(self, path_or_pix) -> None:
        pix = path_or_pix if isinstance(path_or_pix, QPixmap) else load_pixmap(path_or_pix, 16e6)
        self._pix = pix if not pix.isNull() else None
        self._update()

    def clear_image(self) -> None:
        self._pix = None
        self.setPixmap(QPixmap())
        self.setText(self._placeholder)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._update()

    def _update(self):
        if self._pix is None:
            self.setPixmap(QPixmap())
            self.setText(self._placeholder)
            return
        self.setText("")
        dpr = self.devicePixelRatioF()
        scaled = self._pix.scaled(self.size() * dpr, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        scaled.setDevicePixelRatio(dpr)
        self.setPixmap(scaled)


class _ClickVideo(QVideoWidget):
    double_clicked = Signal()

    def mouseDoubleClickEvent(self, e):
        self.double_clicked.emit()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.isFullScreen():
            self.setFullScreen(False)
        else:
            super().keyPressEvent(e)


class VideoPlayer(QWidget):
    """Built-in player: play/pause, seek, time, volume, fullscreen."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.8)
        self.player.setAudioOutput(self.audio)
        self.video = _ClickVideo()
        self.video.setMinimumHeight(180)
        self.video.setStyleSheet("background: black;")
        self.video.double_clicked.connect(self.toggle_fullscreen)
        self.player.setVideoOutput(self.video)

        st = self.style()
        self.btn_play = QPushButton()
        self.btn_play.setObjectName("Icon")
        self.btn_play.setIcon(st.standardIcon(QStyle.SP_MediaPlay))
        self.btn_play.setToolTip("Play / Pause (Space)")
        self.btn_play.clicked.connect(self.toggle)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.seek.sliderPressed.connect(lambda: self.player.setPosition(self.seek.value()))
        self.time = label("0:00 / 0:00", "Small")
        self.btn_mute = QPushButton()
        self.btn_mute.setObjectName("Icon")
        self.btn_mute.setIcon(st.standardIcon(QStyle.SP_MediaVolume))
        self.btn_mute.clicked.connect(self._toggle_mute)
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(80)
        self.vol.setFixedWidth(80)
        self.vol.valueChanged.connect(lambda v: self.audio.setVolume(v / 100))
        self.btn_full = QPushButton("⛶")
        self.btn_full.setObjectName("Icon")
        self.btn_full.setToolTip("Fullscreen (double-click video; Esc to exit)")
        self.btn_full.clicked.connect(self.toggle_fullscreen)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 6, 0, 0)
        bar.addWidget(self.btn_play)
        bar.addWidget(self.seek, 1)
        bar.addWidget(self.time)
        bar.addWidget(self.btn_mute)
        bar.addWidget(self.vol)
        bar.addWidget(self.btn_full)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.video, 1)
        lay.addLayout(bar)

        self.player.positionChanged.connect(self._on_pos)
        self.player.durationChanged.connect(self._on_dur)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.errorOccurred.connect(self._on_error)
        self.error_label = label("", "Error", wrap=True)
        self.error_label.hide()
        lay.addWidget(self.error_label)

    def load(self, path: str | Path, autoplay: bool = False) -> None:
        self.error_label.hide()
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        if autoplay:
            self.player.play()
        else:
            # Show the first frame.
            self.player.play()
            self.player.pause()

    def release(self) -> None:
        """Stop and let go of the file (so it can be renamed or deleted on Windows)."""
        self.player.stop()
        self.player.setSource(QUrl())
        self.seek.setRange(0, 0)
        self.time.setText("0:00 / 0:00")

    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def toggle_fullscreen(self):
        self.video.setFullScreen(not self.video.isFullScreen())

    def _toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.btn_mute.setIcon(self.style().standardIcon(
            QStyle.SP_MediaVolumeMuted if self.audio.isMuted() else QStyle.SP_MediaVolume))

    def _on_pos(self, pos):
        if not self.seek.isSliderDown():
            self.seek.setValue(pos)
        self.time.setText(f"{fmt_duration(pos / 1000)} / {fmt_duration(self.player.duration() / 1000)}")

    def _on_dur(self, dur):
        self.seek.setRange(0, dur)

    def _on_state(self, st):
        icon = QStyle.SP_MediaPause if st == QMediaPlayer.PlayingState else QStyle.SP_MediaPlay
        self.btn_play.setIcon(self.style().standardIcon(icon))

    def _on_error(self, err, text):
        if err != QMediaPlayer.NoError:
            self.error_label.setText(f"Playback problem: {text}")
            self.error_label.show()


class CompareView(QWidget):
    """Before/after split view. Drag to move the divider, scroll to zoom, right-drag to pan."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.before: QPixmap | None = None
        self.after: QPixmap | None = None
        self.split = 0.5
        self.zoom = 1.0
        self.center = QPointF(0.5, 0.5)  # normalized image coords at view center
        self._pan_from: QPointF | None = None
        self.setMinimumSize(320, 200)
        self.setMouseTracking(True)
        self.setCursor(Qt.SplitHCursor)
        self.setToolTip("Drag: move divider · Mouse wheel: zoom · Right-drag: pan · Double-click: reset")

    def set_images(self, before: str, after: str):
        self.before = load_pixmap(before)
        self.after = load_pixmap(after)
        self.zoom, self.center, self.split = 1.0, QPointF(0.5, 0.5), 0.5
        self.update()

    def _target_rect(self) -> QRectF:
        if not self.after or self.after.isNull():
            return QRectF()
        aw, ah = self.after.width(), self.after.height()
        fit = min(self.width() / aw, self.height() / ah)
        s = fit * self.zoom
        w, h = aw * s, ah * s
        x = self.width() / 2 - self.center.x() * w
        y = self.height() / 2 - self.center.y() * h
        return QRectF(x, y, w, h)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000"))
        if not self.after or self.after.isNull() or not self.before or self.before.isNull():
            p.setPen(QColor(style.MUTED))
            p.drawText(self.rect(), Qt.AlignCenter, "No preview yet")
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        r = self._target_rect()
        sx = self.width() * self.split
        p.save()
        p.setClipRect(QRectF(0, 0, sx, self.height()))
        p.drawPixmap(r, self.before, QRectF(self.before.rect()))
        p.restore()
        p.save()
        p.setClipRect(QRectF(sx, 0, self.width() - sx, self.height()))
        p.drawPixmap(r, self.after, QRectF(self.after.rect()))
        p.restore()
        p.setPen(QPen(QColor("white"), 2))
        p.drawLine(QPointF(sx, 0), QPointF(sx, self.height()))
        # handle
        p.setBrush(QColor(style.ACCENT))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(sx, self.height() / 2), 12, 12)
        p.setPen(QColor("white"))
        f = QFont(self.font())
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(sx - 12, self.height() / 2 - 12, 24, 24), Qt.AlignCenter, "⇔")
        self._badge(p, QPointF(12, 12), "BEFORE")
        self._badge(p, QPointF(self.width() - 80, 12), "AFTER")
        if self.zoom > 1.01:
            self._badge(p, QPointF(12, self.height() - 34), f"{self.zoom:.1f}×")

    def _badge(self, p: QPainter, at: QPointF, text: str):
        fm = p.fontMetrics()
        w = fm.horizontalAdvance(text) + 16
        rect = QRectF(at.x(), at.y(), w, 22)
        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        p.fillPath(path, QColor(0, 0, 0, 160))
        p.setPen(QColor("white"))
        p.drawText(rect, Qt.AlignCenter, text)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._set_split(e.position().x())
        elif e.button() in (Qt.RightButton, Qt.MiddleButton):
            self._pan_from = e.position()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self._set_split(e.position().x())
        elif self._pan_from is not None:
            r = self._target_rect()
            if r.width() > 0:
                d = e.position() - self._pan_from
                self._pan_from = e.position()
                self.center = QPointF(self.center.x() - d.x() / r.width(),
                                      self.center.y() - d.y() / r.height())
                self._clamp()
                self.update()

    def mouseReleaseEvent(self, e):
        self._pan_from = None
        self.setCursor(Qt.SplitHCursor)

    def mouseDoubleClickEvent(self, e):
        self.zoom, self.center = 1.0, QPointF(0.5, 0.5)
        self.update()

    def wheelEvent(self, e):
        r = self._target_rect()
        if r.width() <= 0:
            return
        pos = e.position()
        # image coords under cursor
        ix = (pos.x() - r.x()) / r.width()
        iy = (pos.y() - r.y()) / r.height()
        factor = 1.25 if e.angleDelta().y() > 0 else 0.8
        self.zoom = max(1.0, min(12.0, self.zoom * factor))
        r2 = self._target_rect()
        # keep the point under the cursor fixed
        self.center = QPointF(ix - (pos.x() - self.width() / 2) / r2.width(),
                              iy - (pos.y() - self.height() / 2) / r2.height())
        self._clamp()
        self.update()

    def _clamp(self):
        half = 0.5 / self.zoom
        self.center = QPointF(min(1 - half, max(half, self.center.x())),
                              min(1 - half, max(half, self.center.y())))

    def _set_split(self, x: float):
        self.split = min(1.0, max(0.0, x / max(1, self.width())))
        self.update()
