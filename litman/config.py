"""Paths and settings.

Development copy (run.py from the code folder): settings are in config.json in the code folder.
Installed app (LitManager.exe): settings are in %APPDATA%\\LitManager\\config.json, so nothing the
user owns lives in the install folder. The library folder holds the PDFs, the Inbox subfolder and
the .litman data folder (database, models).
"""
import json
import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent

if FROZEN and os.name == "nt":
    SETTINGS_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "LitManager"
elif FROZEN:
    SETTINGS_DIR = Path.home() / "Library" / "Application Support" / "LitManager"
else:
    SETTINGS_DIR = APP_DIR
CONFIG_FILE = SETTINGS_DIR / "config.json"


def _default_library() -> str:
    if not FROZEN and os.name == "nt":
        return r"D:\Library"
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)   # CSIDL_PERSONAL = Documents
            if buf.value:
                return str(Path(buf.value) / "LitManager Library")
        except Exception:
            pass
        return str(Path.home() / "Documents" / "LitManager Library")
    return str(Path.home() / "Library-LitManager")


DEFAULT_LIBRARY = _default_library()

DEFAULTS = {
    "library_dir": DEFAULT_LIBRARY,
    "port": 8765,
    "server_url": "",          # set on a computer that uses a library elsewhere (the Mac)
    # Mac helper: SSH tunnel to the library computer and local folders to watch
    "ssh": {"host": "", "port": 22, "user": "", "local_port": 18765, "remote_port": 8765},
    "mac_watch": [],
}


def _read_file() -> dict:
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    cfg.update(_read_file())
    env = os.environ.get("LITMAN_LIBRARY")
    if env:
        cfg["library_dir"] = env
    return cfg


def save_config(cfg: dict) -> None:
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def needs_library_choice() -> bool:
    """First run of the installed app: no library folder chosen yet."""
    if not FROZEN or os.environ.get("LITMAN_LIBRARY"):
        return False
    f = _read_file()
    return not f.get("library_dir") and not (f.get("server_url") or "").strip()


def _apply(cfg: dict) -> None:
    global CFG, LIBRARY_DIR, IS_CLIENT, CLIENT_DIR, DATA_DIR, INBOX_DIR, DB_PATH, PORT
    CFG = cfg
    LIBRARY_DIR = Path(CFG["library_dir"])
    IS_CLIENT = bool((CFG.get("server_url") or "").strip())
    if os.name == "nt":
        CLIENT_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "LitManager"
    else:
        CLIENT_DIR = Path.home() / "Library" / "Application Support" / "LitManager"
    DATA_DIR = CLIENT_DIR if IS_CLIENT else LIBRARY_DIR / ".litman"
    INBOX_DIR = LIBRARY_DIR / "Inbox"
    DB_PATH = DATA_DIR / "litman.db"
    PORT = int(CFG.get("port", 8765))


def set_library(path: str) -> None:
    """Save the chosen library folder and switch to it (before the service starts)."""
    cfg = load_config()
    cfg["library_dir"] = str(Path(path))
    save_config(cfg)
    _apply(load_config())


_apply(load_config())


def ensure_dirs() -> None:
    LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:  # hide the data folder in Explorer
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(DATA_DIR), 0x02)
        except Exception:
            pass
