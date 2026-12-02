"""Desktop app entry point.

On the library computer it also runs the LitManager service (folder watching, lookups, and the API
used by the Word add-in) and keeps it running from the system tray.
On another computer (server_url set in config.json) it is only a window onto that library.
"""
import sys
import threading
import time

from PySide6.QtCore import Qt, QTimer, QProcess
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .. import config
from .api import Api
from .main_window import MainWindow
from .style import STYLE
from .widgets import app_icon

INSTANCE_KEY = "LitManager-single-instance" + ("" if config.PORT == 8765 else f"-{config.PORT}")


def start_service():
    import uvicorn
    from ..server import app as fastapi_app
    cfg = uvicorn.Config(fastapi_app, host="127.0.0.1", port=config.PORT, log_level="warning", access_log=False)
    server = uvicorn.Server(cfg)
    th = threading.Thread(target=server.run, daemon=True, name="service")
    th.start()
    return server


def code_signature() -> float:
    """Newest modification time of the app's own files; changes when an update is copied in."""
    root = config.APP_DIR
    newest = 0.0
    for p in list((root / "litman").rglob("*.py")) + list((root / "litman").rglob("*.js")) + [root / "run.py"]:
        try:
            newest = max(newest, p.stat().st_mtime)
        except OSError:
            pass
    return newest


def _wait_for_old_instance():
    """After a restart, wait until the previous process has let go of the window and the port."""
    import urllib.request
    for _ in range(60):
        s = QLocalSocket()
        s.connectToServer(INSTANCE_KEY)
        busy = s.waitForConnected(150)
        s.abort()
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{config.PORT}/api/status", timeout=0.5)
            busy = True
        except Exception:
            pass
        if not busy:
            return
        time.sleep(0.25)


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LitManager.App")
        except Exception:
            pass
    start_hidden = "--tray" in sys.argv
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("LitManager")
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(STYLE)

    if "--restarted" in sys.argv:
        _wait_for_old_instance()

    # single instance: a second launch just shows the running window
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(INSTANCE_KEY)
    instance = QLocalServer()
    instance.listen(INSTANCE_KEY)

    if config.needs_library_choice():
        from .dialogs import LibraryChoiceDialog
        dlg = LibraryChoiceDialog(config.DEFAULT_LIBRARY)
        if dlg.exec() != LibraryChoiceDialog.Accepted:
            return 0
        config.set_library(dlg.path())

    cfg = config.load_config()
    remote = (cfg.get("server_url") or "").strip()
    service = None
    if remote:
        api = Api(remote)
        hosting = False
    else:
        api = Api(f"http://127.0.0.1:{config.PORT}")
        hosting = True
        if not api.alive():
            service = start_service()
            for _ in range(100):
                if api.alive():
                    break
                time.sleep(0.1)
            else:
                QMessageBox.critical(None, "LitManager",
                                     f"The LitManager service did not start.\nIs port {config.PORT} used by another program?")
                return 1

    win = MainWindow(api, cfg, hosting=hosting)
    if remote and not api.alive():
        QMessageBox.warning(None, "LitManager", f"Cannot reach the library at {remote}.")

    def show_window():
        win.show()
        win.setWindowState(win.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        win.raise_()
        win.activateWindow()

    def on_instance():
        c = instance.nextPendingConnection()
        if c:
            c.readyRead.connect(show_window)
            c.disconnected.connect(c.deleteLater)
    instance.newConnection.connect(on_instance)

    tray = None

    def quit_all():
        if service:
            service.should_exit = True
        if tray:
            tray.hide()
        app.quit()
    win.quit_requested.connect(quit_all)

    if hosting and QSystemTrayIcon.isSystemTrayAvailable():
        tray = QSystemTrayIcon(app_icon(), app)
        tray.setToolTip("LitManager")
        menu = QMenu()
        menu.addAction("Open LitManager", show_window)
        menu.addSeparator()
        menu.addAction("Quit", quit_all)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda r: show_window() if r in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
        tray.show()
        told = {"v": False}

        def hidden():
            if not told["v"]:
                tray.showMessage("LitManager", "Still running in the tray to watch your folders.",
                                 QSystemTrayIcon.Information, 4000)
                told["v"] = True
        win.hidden_to_tray = hidden
    else:
        win.hosting = False  # no tray: closing the window quits

    # restart by itself when its files are updated, so a new version is never left waiting
    state = {"sig": code_signature(), "pending": None}

    def check_update():
        sig = code_signature()
        if sig == state["sig"]:
            state["pending"] = None
            return
        if state["pending"] != sig:      # wait one more round so the copy has finished
            state["pending"] = sig
            return
        args = [str(config.APP_DIR / "run.py"), "--restarted"]
        if not win.isVisible():
            args.append("--tray")
        if service:
            service.should_exit = True
        instance.close()
        if tray:
            tray.hide()
        QProcess.startDetached(sys.executable, args, str(config.APP_DIR))
        app.quit()
    if not config.FROZEN:     # development copy only; the installed app is updated by its installer
        upd = QTimer(app)
        upd.timeout.connect(check_update)
        upd.start(4000)
    else:
        from .updates import check_later
        check_later(win)

    if not start_hidden:
        show_window()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
