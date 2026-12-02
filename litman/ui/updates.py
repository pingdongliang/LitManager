"""Update check against the latest GitHub release (installed app only).

Nothing is downloaded or installed here: when a newer release exists, a button in the status bar
opens its download page, and the user runs the new installer over the old version.
"""
import json
import re
import urllib.request

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QPushButton

from ..version import UPDATE_REPO, VERSION
from .widgets import run_bg


def _parse(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def latest_release() -> dict:
    url = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
    req = urllib.request.Request(url, headers={"User-Agent": f"LitManager/{VERSION}",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    return {"version": data.get("tag_name", "").lstrip("vV"), "url": data.get("html_url", "")}


def is_newer(remote: str) -> bool:
    try:
        return _parse(remote) > _parse(VERSION)
    except Exception:
        return False


def _show_button(win, rel):
    if getattr(win, "_update_btn", None):
        return
    btn = QPushButton(f"Update {rel['version']}")
    btn.setFlat(True)
    btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(rel["url"])))
    win.statusBar().addPermanentWidget(btn)
    win._update_btn = btn


def check_later(win, delay_ms=15000):
    """Quiet check shortly after start; shows a status-bar button when an update exists."""
    if not UPDATE_REPO:
        return

    def go():
        run_bg(latest_release, on_done=lambda rel: _show_button(win, rel) if is_newer(rel["version"]) else None,
               on_error=lambda _m: None)
    QTimer.singleShot(delay_ms, go)


def check_now(win):
    """Help menu: check and say what was found."""
    def done(rel):
        if is_newer(rel["version"]):
            _show_button(win, rel)
            if QMessageBox.question(win, "LitManager", f"LitManager {rel['version']} is available.\n"
                                    f"You have {VERSION}.\n\nOpen the download page?") == QMessageBox.Yes:
                QDesktopServices.openUrl(QUrl(rel["url"]))
        else:
            QMessageBox.information(win, "LitManager", f"LitManager {VERSION} is the latest version.")
    run_bg(latest_release, on_done=done,
           on_error=lambda m: QMessageBox.warning(win, "LitManager", f"Could not check for updates.\n{m}"))
