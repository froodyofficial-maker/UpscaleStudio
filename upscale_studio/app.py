"""Application bootstrap."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_ID, APP_NAME
from .engine import cleanup_stale_jobs
from .paths import IS_WINDOWS, app_data_dir, find_tools
from .settings import Settings


def _icon_path() -> Path | None:
    for base in (Path(getattr(sys, "_MEIPASS", "")), Path(__file__).resolve().parent.parent):
        p = base / "assets" / "icon.png"
        if p.is_file():
            return p
    return None


def main() -> int:
    if IS_WINDOWS:
        try:  # own taskbar icon/group instead of python.exe's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{APP_ID}.App")
        except Exception:  # noqa: BLE001
            pass
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    icon = _icon_path()
    if icon:
        app.setWindowIcon(QIcon(str(icon)))

    if "--selftest" in sys.argv:
        return _selftest(app)

    from .gui.style import QSS, apply_palette
    apply_palette(app)
    app.setStyleSheet(QSS)

    # Single instance: also makes it safe to purge leftover temp folders.
    lock = QLockFile(str(app_data_dir() / "instance.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, APP_NAME, f"{APP_NAME} is already running.")
        return 0

    settings = Settings()
    cleanup_stale_jobs(Path(settings.get("work_dir")))

    tools = find_tools()
    from .gui.main_window import MainWindow
    win = MainWindow(tools, settings)
    win.show()
    # Open a file passed on the command line / dropped onto the .exe
    for arg in sys.argv[1:]:
        p = Path(arg)
        if p.is_file():
            win.upscale_page.load_source(p)
            break
    rc = app.exec()
    lock.unlock()
    return rc


def _selftest(app: QApplication) -> int:
    """Used by the build: load every module the app needs inside the frozen exe.

    UpscaleStudio.exe --selftest <report.txt>   (exit code 0 = OK)
    """
    import traceback
    i = sys.argv.index("--selftest")
    report = Path(sys.argv[i + 1]) if len(sys.argv) > i + 1 else None
    lines, ok = [], True
    try:
        from PySide6.QtMultimedia import QMediaPlayer  # noqa: F401
        from .gui import library_page, main_window, upscale_page, widgets  # noqa: F401
        from .gui.style import QSS
        from .media import run
        app.setStyleSheet(QSS)
        player = widgets.VideoPlayer()
        player.release()
        lines.append("gui modules + multimedia: OK")
        tools = find_tools()
        lines.append(f"tools: {tools}")
        if not tools.ok:
            ok = False
            lines.append("MISSING: " + ", ".join(tools.missing))
        else:
            for exe in (tools.ffmpeg, tools.ffprobe):
                r = run([exe, "-version"], timeout=60)
                first = r.stdout.decode("utf-8", "replace").splitlines()[:1]
                lines.append(f"{exe.name}: rc={r.returncode} {first}")
                ok &= r.returncode == 0
    except Exception:  # noqa: BLE001
        ok = False
        lines.append(traceback.format_exc())
    lines.append("SELFTEST " + ("PASSED" if ok else "FAILED"))
    if report:
        report.write_text("\n".join(lines), encoding="utf-8")
    return 0 if ok else 1
