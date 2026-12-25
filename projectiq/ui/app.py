"""Application bootstrap."""
from __future__ import annotations

import faulthandler
import logging
import os
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase, QIcon, QPixmap, QPixmapCache
from PySide6.QtWidgets import QApplication, QMessageBox

from .. import __version__
from ..core.db import get_db
from ..core.paths import data_dir, resource_root
from . import icons, theme


def _splash_pixmap(fallback) -> QPixmap:
    """The splash, drawn now at exactly this screen's pixel scale (sharp at 100 %, 125 %, 150 %, 200 %…);
    the bundled picture if drawing fails."""
    try:
        from .brand import screen_dpr, splash_image
        dpr = screen_dpr()
        pm = QPixmap.fromImage(splash_image(int(round(640 * dpr)), int(round(360 * dpr))))
        pm.setDevicePixelRatio(dpr)
        return pm
    except Exception:
        pm = QPixmap(str(fallback))
        if pm.width() >= 1280:
            pm.setDevicePixelRatio(pm.width() / 640)
        return pm


def apply_font(app) -> None:
    """Cormorant Garamond (bundled) for all text; falls back to the system face if it can't be loaded."""
    theme.load_fonts()
    fam = theme.FONT if theme.FONT in QFontDatabase.families() else (
        theme.FONT_FALLBACK if theme.FONT_FALLBACK in QFontDatabase.families() else app.font().family())
    theme.FONT = fam
    f = QFont(fam)
    f.setPointSize(10)
    if fam == "Manrope":
        f.setWeight(QFont.Medium)            # a touch above Regular: crisp on dark glass
    elif fam == theme.DISPLAY:
        f.setWeight(QFont.DemiBold)          # serif fallback: Cormorant's strokes are fine, SemiBold reads better
    f.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(f)


def apply_style(app: QApplication) -> None:
    check = data_dir() / "ui-check.svg"
    check.write_text(icons.svg("check", theme.on(theme.C["accent"]), 3), encoding="utf-8")
    css = theme.stylesheet().replace(":/check.svg", check.as_posix())
    app.setStyleSheet(css)


def _setup_logging():
    log = data_dir() / "projectiq.log"
    logging.basicConfig(filename=str(log), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        faulthandler.enable(open(data_dir() / "crash.log", "a"))
    except Exception:
        pass

    def hook(exc_type, exc, tb):
        logging.error("Unhandled exception", exc_info=(exc_type, exc, tb))
        msg = "".join(traceback.format_exception_only(exc_type, exc)).strip()
        try:
            QMessageBox.critical(None, "ProjectIQ", f"Something went wrong:\n\n{msg}\n\nDetails were saved to "
                                                    f"{log}. Your projects were not affected.")
        except Exception:
            pass
    sys.excepthook = hook


def app_icon() -> QIcon:
    ico = resource_root() / "assets" / "projectiq.ico"
    png = resource_root() / "assets" / "projectiq.png"
    ic = QIcon()
    for p in (ico, png):
        if p.exists():
            ic.addFile(str(p))
    return ic


APP_MUTEX = "ProjectIQ_AppMutex"  # must match AppMutex in packaging/ProjectIQ.iss
_mutex_handles: list = []


def _hold_app_mutex() -> None:
    """Lets the installer and uninstaller see that ProjectIQ is running and ask the user to close it,
    instead of failing with 'Access is denied' on files that are in use."""
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        for name in (APP_MUTEX, "Global\\" + APP_MUTEX):
            h = k32.CreateMutexW(None, False, name)
            if h:
                _mutex_handles.append(h)  # released by Windows when the process exits
    except Exception:
        pass


INSTANCE_SERVER = "ProjectIQ-single-instance"


def _instance_name() -> str:
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    return f"{INSTANCE_SERVER}-{user}"


def _forward_to_running(argv: list[str]) -> bool:
    """If ProjectIQ is already running (perhaps hidden in the notification area), hand it our files and ask it
    to come to the front. Returns True when another instance took over."""
    from PySide6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(_instance_name())
    if not sock.waitForConnected(400):
        return False
    files = [a for a in argv[1:] if not a.startswith("-")]
    msg = "\n".join(["show" if "--background" not in argv else "noop"] + files)
    sock.write(msg.encode("utf-8") + b"\n\x00")
    sock.flush()
    sock.waitForBytesWritten(2000)
    sock.waitForReadyRead(3000)  # the running app answers "ok" once it has the message
    sock.disconnectFromServer()
    return True


def _listen(win, state) -> object:
    from PySide6.QtNetwork import QLocalServer
    server = QLocalServer(win)
    QLocalServer.removeServer(_instance_name())  # clears a stale socket left by a crash
    server.listen(_instance_name())

    def on_conn():
        conn = server.nextPendingConnection()
        if conn is None:
            return

        buf = bytearray()

        def read():
            buf.extend(bytes(conn.readAll()))
            if b"\x00" not in buf:  # wait for the whole message
                return
            lines = bytes(buf).split(b"\x00")[0].decode("utf-8", "ignore").splitlines()
            buf.clear()
            try:
                conn.write(b"ok")
                conn.flush()
            except RuntimeError:
                pass
            if not lines:
                return
            if lines[0] == "show":
                win.bring_to_front()
            for f in lines[1:]:
                if Path(f).suffix.lower() in (".blend", ".drp", ".aep", ".aepx", ".uproject"):
                    win.bring_to_front()
                    state.analyse_path.emit(f)
                    break
        conn.readyRead.connect(read)
        conn.disconnected.connect(conn.deleteLater)
        if conn.bytesAvailable():  # the message can arrive before readyRead is connected
            read()
    server.newConnection.connect(on_conn)
    return server


def rebuild_window(old, mode: str):
    """Switch light/dark instantly inside the running app: restyle, build a fresh window in the new colours on the
    same page and geometry, hand over the single-instance channel and the project timers, then retire the old
    window (straight away, or once a task it is running has finished)."""
    from .main_window import MainWindow
    from .state import state
    from .widgets import busy
    app = QApplication.instance()
    page = old.current_key()
    geo, maxed, visible = old.geometry(), old.isMaximized(), old.isVisible()
    theme.set_mode(mode)
    QPixmapCache.clear()
    apply_style(app)
    if getattr(old, "radial", None) is not None:
        old.radial.stop()
    if old.tray:
        old.tray.hide()
    server = getattr(old, "_instance_server", None)
    new = MainWindow(getattr(old, "_icon", None), takeover=old)
    new.setGeometry(geo)
    new.go(page if page in new.pages else "dashboard", animate=False)
    if server is not None:
        server.close()
        server.deleteLater()
        new._instance_server = _listen(new, state)
    old._quitting = True                      # its close must not quit the app or go to the tray
    old.hide()
    if visible:
        new.showMaximized() if maxed else new.show()
        new.raise_()
        new.activateWindow()

    def retire():
        if busy():
            QTimer.singleShot(2000, retire)
            return
        old.deleteLater()
    retire()
    state.settings_changed.emit()
    return new


def restart_app(win, page: str | None = None) -> bool:
    """Reopen ProjectIQ (used to switch light/dark): the new window comes back on the same page, without the
    splash screen. The running copy lets go of its single-instance channel first so the new one starts fresh."""
    from PySide6.QtCore import QProcess
    from PySide6.QtNetwork import QLocalServer
    args = [a for a in (sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv)
            if a not in ("--background", "--no-splash")]
    if "--page" in args:
        i = args.index("--page")
        del args[i:i + 2]
    args += ["--no-splash"] + (["--page", page] if page else [])
    server = getattr(win, "_instance_server", None)
    if server is not None:
        server.close()
        QLocalServer.removeServer(_instance_name())
    if not QProcess.startDetached(sys.executable, args):
        if server is not None:
            server.listen(_instance_name())
        return False
    win.quit_app()
    return True


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv
    if sys.platform == "win32":
        _hold_app_mutex()
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ProjectIQ.Desktop")
        except Exception:
            pass
    from . import platform_text
    platform_text.install()                  # Mac words (Cmd, Finder, this Mac…) everywhere on a Mac
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName("ProjectIQ")
    app.setOrganizationName("ProjectIQ")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    _setup_logging()
    smoke = "--smoke-test" in argv
    if not smoke and _forward_to_running(argv):
        return 0
    QPixmapCache.setCacheLimit(200 * 1024)

    apply_font(app)
    db = get_db()
    theme.set_mode(theme.resolve(db.get_setting("appearance.mode", theme.DEFAULT_MODE)))
    theme.set_accent(db.get_setting("appearance.accent", theme.DEFAULT_ACCENT))
    apply_style(app)
    if not smoke:
        from . import dialogs
        dialogs.install()                    # ProjectIQ-styled message boxes everywhere
    icon = app_icon()
    app.setWindowIcon(icon)

    background = "--background" in argv and not smoke
    splash = None
    sp = resource_root() / "assets" / "splash.png"
    if not background and "--no-splash" not in argv:
        spm = _splash_pixmap(sp)
        from PySide6.QtCore import QRectF
        from .fx import FillSplash
        h = spm.height() / spm.devicePixelRatio()            # where brand.splash_image puts the mark
        w = spm.width() / spm.devicePixelRatio()
        m = h * 0.30
        splash = FillSplash(spm, QRectF(w * 0.135, h * 0.5 - m / 2 - h * 0.04, m, m))
        app.processEvents()

    from .main_window import MainWindow
    from .state import state
    MainWindow.on_progress = splash.progress if splash else None
    win = MainWindow(icon)
    MainWindow.on_progress = None
    start = (db.get_setting("appearance.start_page", "Dashboard") or "Dashboard").lower()
    if "--page" in argv:  # reopened after switching light/dark: back on the page the user was on
        i = argv.index("--page")
        start = argv[i + 1] if i + 1 < len(argv) else start
    win.go(start if start in win.pages else "dashboard", animate=False)
    if not smoke:
        win._instance_server = _listen(win, state)
    if background and win.tray:
        pass  # started with Windows: stay in the notification area, keep timing projects
    else:
        win.show()
    if splash:
        splash.finish(win)

    # macOS: Finder hands files to an app as "open document" events, not on the command line
    if sys.platform == "darwin":
        from PySide6.QtCore import QEvent, QObject

        class _FileOpen(QObject):
            def eventFilter(self, obj, ev):
                if ev.type() == QEvent.FileOpen and ev.file():
                    if Path(ev.file()).suffix.lower() in (".blend", ".drp", ".aep", ".aepx", ".uproject"):
                        state.analyse_path.emit(ev.file())
                    win.bring_to_front()
                    return True
                return False
        app._piq_fileopen = _FileOpen()
        app.installEventFilter(app._piq_fileopen)

    # file passed on the command line (e.g. "Open with ProjectIQ")
    files = [a for a in argv[1:] if not a.startswith("-") and Path(a).suffix.lower() in
             (".blend", ".drp", ".aep", ".aepx", ".uproject")]
    if files:
        QTimer.singleShot(300, lambda: state.analyse_path.emit(files[0]))
    if db.get_setting("updates.auto", True):
        QTimer.singleShot(4000, lambda: win.pages["settings"].check_updates(silent=True))
    if "--smoke-test" in argv:
        # used by the build pipeline: check the 3D/glass renderers, visit every workspace, then exit cleanly
        try:
            from .liquid import renderer
            img = renderer().render(96, 96, [(48, 48, 20), (66, 60, 10)])
            glass = renderer().render_glass(img, [(48, 48, 18)])
            if img.pixelColor(48, 48).alpha() != 255 or glass.pixelColor(2, 2).alpha() != 0:
                raise RuntimeError("liquid renderer produced an unexpected image")
            logging.info("liquid ok")
        except Exception:
            logging.exception("liquid rendering failed")
            return 3

        def tour(i=0):
            keys = list(win.pages)
            if i < len(keys):
                win.go(keys[i])
                QTimer.singleShot(400, lambda: tour(i + 1))
            else:
                out = os.environ.get("PROJECTIQ_SMOKE_OUT")
                if out:
                    win.grab().save(out)
                logging.info("smoke test ok")
                app.exit(0)
        QTimer.singleShot(800, tour)
    return app.exec()
