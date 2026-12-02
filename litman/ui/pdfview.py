"""Built-in PDF reader tab.

PdfTab shows the PDF in the Chromium viewer that comes with PySide6 (text can be selected and copied).
When that viewer is not available it falls back to the plain Qt one (BasicPdfTab), which cannot select text.
"""
import re

from PySide6.QtCore import Qt, QModelIndex, QPointF, QSettings, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QSpinBox, QToolButton, QVBoxLayout, QWidget,
                               QComboBox, QApplication, QSplitter)

try:                                            # must be imported before the QApplication exists
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    HAVE_WEB = True
except Exception:                               # noqa: BLE001
    HAVE_WEB = False


def _probes(sentence: str) -> list:
    """Short phrases to look for, most distinctive first."""
    words = re.findall(r"[A-Za-z0-9\u00c0-\uffff][A-Za-z0-9\u00c0-\uffff\-]{2,}", sentence)
    if not words:
        return []
    order = sorted(range(len(words)), key=lambda i: -len(words[i]))
    out, seen = [], set()

    def add(txt):
        t = txt.strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)

    for i in order[:3]:
        for n in (4, 3):
            start = max(0, min(i - n // 2, len(words) - n))
            add(" ".join(words[start:start + n]))
        add(words[i])
    return out[:6]


class BasicPdfTab(QWidget):
    def __init__(self, path, title="", parent=None):
        super().__init__(parent)
        self.path = path
        self.doc = QPdfDocument(self)
        self.view = QPdfView(self)
        self.view.setDocument(self.doc)
        self.view.setPageMode(QPdfView.PageMode.MultiPage)
        self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.search = QPdfSearchModel(self)
        self.search.setDocument(self.doc)
        self.view.setSearchModel(self.search)
        self._hit = -1

        bar = QHBoxLayout()
        bar.setContentsMargins(8, 4, 8, 4)
        bar.setSpacing(4)
        self.page = QSpinBox()
        self.page.setMinimum(1)
        self.page.setFixedWidth(64)
        self.page.editingFinished.connect(self._goto)
        self.pages = QLabel("/ 0")
        bar.addWidget(QLabel("Page"))
        bar.addWidget(self.page)
        bar.addWidget(self.pages)
        bar.addSpacing(12)
        zo = QToolButton(text="−")
        zo.clicked.connect(lambda: self._zoom(1 / 1.2))
        zi = QToolButton(text="+")
        zi.clicked.connect(lambda: self._zoom(1.2))
        self.zoom = QComboBox()
        self.zoom.addItems(["Fit width", "Fit page", "75%", "100%", "125%", "150%", "200%"])
        self.zoom.activated.connect(self._zoom_choice)
        bar.addWidget(zo)
        bar.addWidget(self.zoom)
        bar.addWidget(zi)
        bar.addStretch(1)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find in PDF")
        self.find.setClearButtonEnabled(True)
        self.find.setFixedWidth(220)
        self.find.returnPressed.connect(self._next)
        self.find.textChanged.connect(self._search)
        self.hits = QLabel("")
        self.hits.setObjectName("metaLabel")
        prev = QToolButton(text="↑")
        prev.clicked.connect(self._prev)
        nxt = QToolButton(text="↓")
        nxt.clicked.connect(self._next)
        bar.addWidget(self.find)
        bar.addWidget(self.hits)
        bar.addWidget(prev)
        bar.addWidget(nxt)
        ext = QToolButton(text="Open externally")
        ext.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.path)))
        bar.addSpacing(8)
        bar.addWidget(ext)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        barw = QWidget()
        barw.setObjectName("pdfBar")
        barw.setLayout(bar)
        lay.addWidget(barw)
        lay.addWidget(self.view, 1)
        self.bar = bar

        nav = self.view.pageNavigator()
        nav.currentPageChanged.connect(lambda p: self.page.setValue(p + 1))
        self.doc.statusChanged.connect(self._loaded)
        QShortcut(QKeySequence.Find, self, activated=lambda: (self.find.setFocus(), self.find.selectAll()))
        self.doc.load(path)

    def _loaded(self, st):
        if st == QPdfDocument.Status.Ready:
            n = self.doc.pageCount()
            self.page.setMaximum(max(1, n))
            self.pages.setText(f"/ {n}")

    def _goto(self):
        self.view.pageNavigator().jump(self.page.value() - 1, QPointF(), self.view.pageNavigator().currentZoom())

    def _zoom(self, f):
        self.view.setZoomMode(QPdfView.ZoomMode.Custom)
        self.view.setZoomFactor(max(0.25, min(5.0, self.view.zoomFactor() * f)))
        self.zoom.setCurrentText(f"{round(self.view.zoomFactor() * 100)}%")

    def _zoom_choice(self, i):
        t = self.zoom.itemText(i)
        if t == "Fit width":
            self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        elif t == "Fit page":
            self.view.setZoomMode(QPdfView.ZoomMode.FitInView)
        else:
            self.view.setZoomMode(QPdfView.ZoomMode.Custom)
            self.view.setZoomFactor(int(t.rstrip("%")) / 100)

    def _search(self, text):
        self.search.setSearchString(text)
        self._hit = -1
        self.hits.setText("")

    def _count(self):
        try:
            return self.search.rowCount(QModelIndex())
        except TypeError:
            return self.search.rowCount()

    def _jump_hit(self):
        n = self._count()
        if not n:
            self.hits.setText("0" if self.find.text() else "")
            return
        self._hit %= n
        link = self.search.resultAtIndex(self._hit)
        self.view.setCurrentSearchResultIndex(self._hit)
        self.view.pageNavigator().jump(link)
        self.hits.setText(f"{self._hit + 1}/{n}")

    def _next(self):
        self._hit += 1
        self._jump_hit()

    def _prev(self):
        self._hit -= 1
        self._jump_hit()

    def goto(self, page, find=""):
        """Show a page and, when given, find a sentence on it."""
        def apply():
            try:
                self._target_page = max(1, min(int(page), self.doc.pageCount() or 1)) - 1
            except (TypeError, ValueError):
                self._target_page = 0
            self.page.setValue(self._target_page + 1)
            self._goto()
            if find:
                self._probes = _probes(find)
                self._probe_step = 0
                self._try_find()
        if self.doc.status() == QPdfDocument.Status.Ready:
            apply()
        else:
            self._pending = apply
            self.doc.statusChanged.connect(lambda st: (st == QPdfDocument.Status.Ready and self._run_pending()))

    def _try_find(self):
        """Try a few short, distinctive parts of the sentence: a PDF's text layer breaks long phrases."""
        if self._probe_step >= len(self._probes):
            self.find.setText(self._probes[0] if self._probes else "")
            return
        self.find.setText(self._probes[self._probe_step])
        self._probe_step += 1
        self._tries = 0
        QTimer.singleShot(250, self._check_find)

    def _check_find(self):
        if self._count() > 0:
            self._hit = self._first_on_target() - 1
            self._next()
            return
        self._tries += 1
        if self._tries < 3:                     # the search runs in the background
            QTimer.singleShot(250, self._check_find)
        else:
            self._try_find()

    def locate(self, text):
        """Find a reference entry: the reference list is near the end, so the last hit wins."""
        self._probes = _entry_probes(text)
        self._probe_step = 0
        self._target_page = -2
        self._try_find()

    def _first_on_target(self):
        """Prefer a hit on the page we were asked for."""
        if getattr(self, "_target_page", -1) == -2:
            return max(0, self._count() - 1)
        for i in range(self._count()):
            try:
                if self.search.resultAtIndex(i).page() == getattr(self, "_target_page", -1):
                    return i
            except Exception:
                break
        return 0

    def _run_pending(self):
        fn = getattr(self, "_pending", None)
        if fn:
            self._pending = None
            QTimer.singleShot(50, fn)

    def close_doc(self):
        self.doc.close()


def _entry_probes(text: str) -> list:
    """Short runs of words from a reference entry's title, which rarely occur elsewhere in the paper."""
    words = re.findall(r"[A-Za-z0-9\u00c0-\uffff][A-Za-z0-9\u00c0-\uffff\-]*", text or "")
    if len(words) < 4:
        return [text.strip()[:60]] if text and text.strip() else []
    out = []
    for frac in (0.35, 0.5, 0.25, 0.65):
        i = min(int(len(words) * frac), len(words) - 4)
        for n in (4, 3):
            p = " ".join(words[i:i + n])
            if p not in out:
                out.append(p)
    return out[:6]


def clean_copied(text: str) -> str:
    """Text copied from a PDF as flowing paragraphs: no line breaks, no end-of-line hyphens."""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"(?<=[a-z])[-\u00ad\u2010]\n(?=[a-z])", "", t)
    paras = re.split(r"\n[ \t]*\n+", t)
    return "\n\n".join(re.sub(r"[ \t]*\n[ \t]*", " ", p).strip() for p in paras).strip()


class WebPdfTab(QWidget):
    failed = Signal()

    def __init__(self, path, title="", parent=None):
        super().__init__(parent)
        self.path = path
        self._loaded = False
        self._after_load = None
        self._probes, self._round = [], 0
        self._find_id = 0
        self._fixing = False
        self._jumps = 0

        self.view = QWebEngineView(self)
        st = self.view.settings()
        st.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)
        st.setAttribute(QWebEngineSettings.WebAttribute.PdfViewerEnabled, True)
        self.view.loadFinished.connect(self._on_loaded)
        self.view.renderProcessTerminated.connect(self._on_crash)

        bar = QHBoxLayout()
        bar.setContentsMargins(8, 4, 8, 4)
        bar.setSpacing(4)
        bar.addStretch(1)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find in PDF")
        self.find.setClearButtonEnabled(True)
        self.find.setFixedWidth(220)
        self.find.returnPressed.connect(self._next)
        self.find.textChanged.connect(lambda t: self._find(t))
        self.hits = QLabel("")
        self.hits.setObjectName("metaLabel")
        prev = QToolButton(text="\u2191")
        prev.clicked.connect(self._prev)
        nxt = QToolButton(text="\u2193")
        nxt.clicked.connect(self._next)
        ext = QToolButton(text="Open externally")
        ext.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.path)))
        for w in (self.find, self.hits, prev, nxt):
            bar.addWidget(w)
        bar.addSpacing(8)
        bar.addWidget(ext)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        barw = QWidget()
        barw.setObjectName("pdfBar")
        barw.setLayout(bar)
        lay.addWidget(barw)
        lay.addWidget(self.view, 1)
        self.bar = bar

        QShortcut(QKeySequence.Find, self, activated=lambda: (self.find.setFocus(), self.find.selectAll()))
        QGuiApplication.clipboard().dataChanged.connect(self._clipboard_changed)
        self.view.load(self._url(1))

    # ---- loading
    def _url(self, page):
        u = QUrl.fromLocalFile(self.path)
        self._jumps += 1
        u.setQuery(f"j={self._jumps}")                   # a new address each time, so the viewer really moves
        u.setFragment(f"page={max(1, int(page))}")
        return u

    def _on_loaded(self, ok):
        self._loaded = True
        fn, self._after_load = self._after_load, None
        if fn:
            fn()

    def _on_crash(self, status, code):
        if status != QWebEnginePage.RenderProcessTerminationStatus.NormalTerminationStatus:
            self.failed.emit()

    # ---- copy
    def _has_focus(self):
        w = QApplication.focusWidget()
        return w is not None and (w is self.view or self.view.isAncestorOf(w))

    def _clipboard_changed(self):
        if self._fixing or not self._has_focus():
            return
        cb = QGuiApplication.clipboard()
        text = cb.text()
        fixed = clean_copied(text) if text else ""
        if fixed and fixed != text:
            def put():
                self._fixing = True
                try:
                    cb.setText(fixed)
                finally:
                    self._fixing = False
            QTimer.singleShot(0, put)

    # ---- find
    def _find(self, text, back=False, done=None):
        self._find_id += 1
        fid = self._find_id
        flags = QWebEnginePage.FindFlag.FindBackward if back else QWebEnginePage.FindFlag(0)

        def result(r):
            if fid != self._find_id:
                return
            n = r.numberOfMatches()
            self.hits.setText(f"{r.activeMatch()}/{n}" if n else ("0" if text else ""))
            if done:
                done(n)
        self.view.page().findText(text, flags, result)

    def _next(self):
        self._find(self.find.text())

    def _prev(self):
        self._find(self.find.text(), back=True)

    # ---- jump to a page / sentence
    def goto(self, page, find=""):
        """Show a page and, when given, find a sentence on it."""
        try:
            page = max(1, int(page))
        except (TypeError, ValueError):
            page = 1

        def start_find():
            self._back = False
            ps = _probes(find) if find else []
            self._probes = [x for x in ps if " " in x] + [x for x in ps if " " not in x]   # phrases first
            self._round = 0
            if self._probes:
                QTimer.singleShot(500, lambda: self._try_probe(0))

        self.find.blockSignals(True)
        self.find.clear()
        self.find.blockSignals(False)
        self.hits.setText("")
        self._find("")
        self._loaded = False
        self._after_load = start_find
        self.view.load(self._url(page))

    def locate(self, text):
        """Find a reference entry: search backwards, so the hit in the reference list (near the end) comes first."""
        self._probes = _entry_probes(text)
        self._round = 5                                  # no retries: the document is already open
        self._back = True
        self._try_probe(0)

    def _try_probe(self, i):
        """Short, distinctive parts of the sentence: a PDF's text layer breaks long phrases."""
        if i >= len(self._probes):
            self._round += 1                             # the document may still be loading
            if self._round < 6:
                QTimer.singleShot(700, lambda: self._try_probe(0))
            return
        probe = self._probes[i]

        back = getattr(self, "_back", False)

        def done(n):
            if n:
                self._back = False
                self.find.blockSignals(True)
                self.find.setText(probe)
                self.find.blockSignals(False)
            else:
                self.hits.setText("")
                self._try_probe(i + 1)
        self._find(probe, back=back, done=done)

    def close_doc(self):
        try:
            QGuiApplication.clipboard().dataChanged.disconnect(self._clipboard_changed)
        except (RuntimeError, TypeError):
            pass
        self._probes = []
        self.view.setUrl(QUrl("about:blank"))


class PdfTab(QWidget):
    """The PDF tab used by the main window: the PDF and, beside it, the paper's reference list."""

    def __init__(self, path, title="", parent=None, refs=None):
        super().__init__(parent)
        self.path, self.title = path, title
        self._last = None
        self.refs = refs
        self.split = QSplitter(Qt.Horizontal, self)
        self.split.setChildrenCollapsible(False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.split)
        self.inner = None
        if HAVE_WEB:
            try:
                self.inner = WebPdfTab(path, title)
                self.inner.failed.connect(self._fall_back)
            except Exception:                            # noqa: BLE001
                self.inner = None
        if self.inner is None:
            self.inner = BasicPdfTab(path, title)
        self.split.addWidget(self.inner)
        self.toggle = None
        if refs is not None:
            self.split.addWidget(refs)
            self.split.setStretchFactor(0, 1)
            refs.locate.connect(self.locate)
            refs.set_can_locate(True)
            self._add_toggle()
            st = QSettings("LitManager", "LitManager")
            w = int(st.value("pdf/refs_width", 460) or 460)
            QTimer.singleShot(0, lambda: self.split.setSizes([max(300, self.width() - w), w]))
            self.show_refs(str(st.value("pdf/refs_visible", "true")).lower() != "false", save=False)
            self.split.splitterMoved.connect(self._save_width)

    def _add_toggle(self):
        self.toggle = QToolButton(text="References")
        self.toggle.setCheckable(True)
        self.toggle.setChecked(True)
        self.toggle.toggled.connect(lambda on: self.show_refs(on))
        self.inner.bar.addSpacing(8)
        self.inner.bar.addWidget(self.toggle)

    def show_refs(self, on, save=True):
        if self.refs is None:
            return
        self.refs.setVisible(on)
        if self.toggle and self.toggle.isChecked() != on:
            self.toggle.blockSignals(True)
            self.toggle.setChecked(on)
            self.toggle.blockSignals(False)
        if save:
            QSettings("LitManager", "LitManager").setValue("pdf/refs_visible", "true" if on else "false")

    def _save_width(self, *_):
        sizes = self.split.sizes()
        if len(sizes) > 1 and sizes[1] > 0:
            QSettings("LitManager", "LitManager").setValue("pdf/refs_width", sizes[1])

    def _fall_back(self):
        if isinstance(self.inner, BasicPdfTab):
            return
        old = self.inner
        sizes = self.split.sizes()
        old.close_doc()
        self.inner = BasicPdfTab(self.path, self.title)
        self.split.replaceWidget(0, self.inner)
        old.deleteLater()
        if self.refs is not None:
            self._add_toggle()
            self.toggle.setChecked(self.refs.isVisible())
            self.split.setSizes(sizes)
        if self._last:
            self.inner.goto(*self._last)

    def goto(self, page, find=""):
        self._last = (page, find)
        self.inner.goto(page, find)

    def locate(self, text):
        self.inner.locate(text)

    def close_doc(self):
        self.inner.close_doc()
