# PyInstaller spec: builds build\dist\LitManager\LitManager.exe (one folder, no console).
# Run through installer\build.ps1.
import os
import re

import pefile
from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

hidden = collect_submodules("uvicorn") + collect_submodules("litman") + ["litman.server"]

a = Analysis(
    [os.path.join(ROOT, "run.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "litman", "csl"), os.path.join("litman", "csl"))],
    hiddenimports=hidden,
    excludes=["tkinter", "_tkinter", "matplotlib", "IPython", "pytest", "pymupdf4llm"],
    noarchive=False,
)

# ---------------------------------------------------------------- trim Qt
# The QtWebEngine hook pulls in all of QML (Quick3D, Charts, controls...). Keep only the Qt DLLs that
# the modules LitManager imports, and the plugins it needs, actually depend on.
QT_MODULES = ["QtCore", "QtGui", "QtWidgets", "QtNetwork", "QtQml", "QtPdf", "QtPdfWidgets",
              "QtWebEngineCore", "QtWebEngineWidgets", "QtWebChannel", "QtPrintSupport"]
KEEP_PLUGINS = {"platforms", "styles", "imageformats", "iconengines", "tls", "networkinformation",
                "generic", "platforminputcontexts"}


def _norm(p):
    return p.replace("\\", "/")


def _plugin_dir(dest):
    m = re.match(r"PySide6/plugins/([^/]+)/", _norm(dest))
    return m.group(1) if m else None


def _imports(path):
    try:
        pe = pefile.PE(path, fast_load=True)
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        return {e.dll.decode().lower() for e in getattr(pe, "DIRECTORY_ENTRY_IMPORT", [])}
    except Exception:
        return set()


qt_dlls = {os.path.basename(src).lower(): src for dest, src, kind in a.binaries
           if re.match(r"qt6\w*\.dll$", os.path.basename(src).lower()) and _norm(dest).startswith("PySide6/")}
roots = [src for dest, src, kind in a.binaries
         if (_norm(dest).startswith("PySide6/") and os.path.basename(src).split(".")[0] in QT_MODULES
             and src.lower().endswith(".pyd"))
         or (_norm(dest).startswith("PySide6/") and src.lower().endswith(".exe"))
         or _plugin_dir(dest) in KEEP_PLUGINS]
keep, todo = set(), list(roots)
while todo:
    for dep in _imports(todo.pop()):
        if dep in qt_dlls and dep not in keep:
            keep.add(dep)
            todo.append(qt_dlls[dep])


def _wanted(dest):
    d = _norm(dest)
    name = os.path.basename(d).lower()
    if d.startswith("PySide6/qml/") or d.startswith("PySide6/translations/") and d.endswith(".qm"):
        return False
    if "/qtwebengine_locales/" in d and name != "en-us.pak":
        return False
    if name.startswith("qtwebengine_devtools_resources"):
        return False
    pd = _plugin_dir(d)
    if pd is not None and pd not in KEEP_PLUGINS:
        return False
    if d.startswith("PySide6/") and name in qt_dlls and name not in keep:
        return False
    return True


a.binaries = [b for b in a.binaries if _wanted(b[0])]
a.datas = [b for b in a.datas if _wanted(b[0])]

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LitManager",
    icon=os.path.join(ROOT, "litman.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="LitManager", upx=False)
