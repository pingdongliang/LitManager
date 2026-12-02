"""Reusable Qt widgets and helpers."""
import traceback

from PySide6.QtCore import QObject, QRect, QRunnable, QSize, Qt, QThreadPool, Signal, QPoint
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap, QPen, QBrush
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLayout, QPlainTextEdit, QSizePolicy, QToolButton,
                               QWidget, QFrame)


# ---------------------------------------------------------------- background calls

class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    def __init__(self, fn, args, kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = _Signals()

    def run(self):
        try:
            res = self.fn(*self.args, **self.kwargs)
        except Exception as e:  # noqa
            msg = str(e) or e.__class__.__name__
            if not getattr(e, "__module__", "").startswith("litman"):
                traceback.print_exc()
            self.signals.failed.emit(msg)
        else:
            self.signals.done.emit(res)


_keep = set()


def run_bg(fn, *args, on_done=None, on_error=None, **kwargs):
    """Run fn in the thread pool; callbacks run on the UI thread."""
    task = _Task(fn, args, kwargs)
    _keep.add(task.signals)

    def finish(cb, val):
        _keep.discard(task.signals)
        if cb:
            cb(val)
    task.signals.done.connect(lambda v: finish(on_done, v))
    task.signals.failed.connect(lambda m: finish(on_error, m))
    QThreadPool.globalInstance().start(task)


# ---------------------------------------------------------------- flow layout

class FlowLayout(QLayout):
    def __init__(self, parent=None, spacing=5):
        super().__init__(parent)
        self._items = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s + QSize(2, 2)

    def clear(self):
        while self._items:
            it = self._items.pop()
            if it.widget():
                it.widget().deleteLater()

    def _do(self, rect, test):
        x, y, line_h = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            nx = x + hint.width() + self._sp
            if nx - self._sp > rect.right() and line_h > 0:
                x = rect.x()
                y += line_h + self._sp
                nx = x + hint.width() + self._sp
                line_h = 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x = nx
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


class Chip(QFrame):
    removed = Signal()
    clicked = Signal()

    def __init__(self, text, removable=True, dashed=False, parent=None):
        super().__init__(parent)
        self.setObjectName("chip")
        self.setProperty("dashed", dashed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 1, 4 if removable else 8, 1)
        lay.setSpacing(2)
        lab = QLabel(text)
        lab.setObjectName("chipText")
        lay.addWidget(lab)
        if removable:
            b = QToolButton()
            b.setObjectName("chipX")
            b.setText("×")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(self.removed.emit)
            lay.addWidget(b)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def mouseReleaseEvent(self, e):
        self.clicked.emit()
        super().mouseReleaseEvent(e)


class FocusOutEdit(QPlainTextEdit):
    """Plain text editor that reports when editing ends."""
    editingFinished = Signal()

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._orig = ""

    def setText(self, t):
        self._orig = t or ""
        self.setPlainText(self._orig)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if self.toPlainText() != self._orig:
            self._orig = self.toPlainText()
            self.editingFinished.emit()


class AutoHeightEdit(FocusOutEdit):
    """Grows to fit its text (used for titles and short fields)."""

    def __init__(self, *a, min_lines=1, **k):
        super().__init__(*a, **k)
        self.min_lines = min_lines
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def _fit(self, *_):
        doc_h = self.document().size().height()
        lh = self.fontMetrics().lineSpacing()
        h = max(doc_h, self.min_lines) * lh  # plain-text layouts report height in lines
        m = self.contentsMargins()
        self.setFixedHeight(int(h + m.top() + m.bottom() + 2 * self.document().documentMargin()))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.min_lines == 1:
            self.clearFocus()
            return
        super().keyPressEvent(e)


# ---------------------------------------------------------------- icons

def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256, 512, 1024):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        s = size / 32.0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0f766e"))
        p.drawRoundedRect(4 * s, 5 * s, 7 * s, 23 * s, 1.6 * s, 1.6 * s)
        p.setBrush(QColor("#14b8a6"))
        p.drawRoundedRect(12.5 * s, 8 * s, 7 * s, 20 * s, 1.6 * s, 1.6 * s)
        p.save()
        p.translate(24 * s, 16 * s)
        p.rotate(14)
        p.setBrush(QColor("#115e59"))
        p.drawRoundedRect(-3.5 * s, -11.5 * s, 7 * s, 23 * s, 1.6 * s, 1.6 * s)
        p.restore()
        p.end()
        icon.addPixmap(pm)
    return icon


def pdf_icon(dark=False) -> QIcon:
    pm = QPixmap(32, 32)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor("#c2410c" if not dark else "#fb923c"), 2))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(7, 3, 18, 26, 3, 3)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(QColor("#c2410c" if not dark else "#fb923c")))
    p.drawRoundedRect(4, 15, 24, 10, 2, 2)
    f = QFont()
    f.setPixelSize(8)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("white"))
    p.drawText(QRect(4, 15, 24, 10), Qt.AlignCenter, "PDF")
    p.end()
    return QIcon(pm)


def dot_icon(color="#0f766e", size=10) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)


def hline():
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setObjectName("hline")
    return f


def lab_icon() -> QIcon:
    """Small 'people' glyph for labs."""
    icon = QIcon()
    for size in (16, 32):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        s = size / 16.0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#5b8f8a"))
        p.drawEllipse(int(2 * s), int(3 * s), int(4 * s), int(4 * s))
        p.drawRoundedRect(int(0.5 * s), int(8 * s), int(7 * s), int(6 * s), 2 * s, 2 * s)
        p.setBrush(QColor("#0f766e"))
        p.drawEllipse(int(8.5 * s), int(1.5 * s), int(5 * s), int(5 * s))
        p.drawRoundedRect(int(6.5 * s), int(7.5 * s), int(9 * s), int(7 * s), 2.5 * s, 2.5 * s)
        p.end()
        icon.addPixmap(pm)
    return icon
