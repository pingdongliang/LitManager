"""Methods tab: find how something was done, by method name or by description."""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from .widgets import run_bg


class MethodsTab(QWidget):
    openPdf = Signal(int, int, str)        # item id, page, text to find
    selectItem = Signal(int)
    status = Signal(str)

    def __init__(self, api, labs, parent=None):
        super().__init__(parent)
        self.api = api
        self.rows, self.names = [], []
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("pdfBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(12, 6, 12, 6)
        t = QLabel("Methods")
        t.setObjectName("listTitle")
        h.addWidget(t)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Method name or description")
        self.q.setClearButtonEnabled(True)
        self.q.setMinimumWidth(380)
        h.addWidget(self.q, 1)
        self.lab = QComboBox()
        self.lab.addItem("All labs", None)
        for lab in sorted(labs, key=lambda l: l["name"].lower()):
            self.lab.addItem(lab["name"], lab["id"])
        self.lab.currentIndexChanged.connect(lambda _: self.run())
        h.addWidget(self.lab)
        self.summary = QLabel("")
        self.summary.setObjectName("metaLabel")
        h.addWidget(self.summary)
        h.addStretch(1)
        v.addWidget(bar)

        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("itemsTable")
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.itemSelectionChanged.connect(self.show_text)
        self.table.doubleClicked.connect(lambda idx: self.activate(idx.row()))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        split.addWidget(self.table)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setObjectName("abstractEdit")
        split.addWidget(self.text)
        split.setSizes([520, 200])
        v.addWidget(split, 1)

        self.timer = QTimer(self, singleShot=True, interval=350)
        self.timer.timeout.connect(self.run)
        self.q.textChanged.connect(lambda _: self.timer.start())
        self.q.returnPressed.connect(self.run)
        self.seq = 0
        self.run()

    def set_query(self, text):
        self.q.setText(text)
        self.run()

    def run(self):
        self.seq += 1
        seq = self.seq
        self.summary.setText("Searching…")
        run_bg(self.api.post, "/api/methods", {"q": self.q.text().strip(), "lab": self.lab.currentData()},
               on_done=lambda r: seq == self.seq and self.fill(r), on_error=lambda m: self.summary.setText(m))

    def fill(self, res):
        self.rows, self.names = res.get("results", []), res.get("names", [])
        self.text.setPlainText("")
        self.table.setSortingEnabled(False)
        if self.names and not self.rows:
            self.mode = "names"
            self.table.setColumnCount(2)
            self.table.setHorizontalHeaderLabels(["Method heading", "Papers"])
            self.table.setRowCount(len(self.names))
            for i, n in enumerate(self.names):
                self.table.setItem(i, 0, QTableWidgetItem(n["name"]))
                c = QTableWidgetItem()
                c.setData(Qt.DisplayRole, n["papers"])
                c.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, 1, c)
            hh = self.table.horizontalHeader()
            hh.setSectionResizeMode(0, QHeaderView.Stretch)
            hh.resizeSection(1, 80)
            self.table.setSortingEnabled(True)
            self.summary.setText(f"{len(self.names)} method headings found in Methods sections")
            return
        self.mode = "results"
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["Paper", "Lab", "Method", "Text", "Page"])
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            vals = [r["label"], r["labs"], r["heading"], r["text"], str(r["page"] or "")]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c == 0:
                    it.setToolTip(r["title"])
                if c == 4:
                    it.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, c, it)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        for col, w in ((0, 170), (1, 150), (2, 210), (4, 54)):
            hh.resizeSection(col, w)
        self.summary.setText(res.get("note") or f"{len(self.rows)} passages")
        if self.rows:
            self.table.selectRow(0)

    def _row(self):
        sel = self.table.selectionModel().selectedRows()
        return sel[0].row() if sel else -1

    def show_text(self):
        i = self._row()
        if getattr(self, "mode", "") == "results" and 0 <= i < len(self.rows):
            r = self.rows[i]
            head = f"{r['label']} — {r['title']}\n" + (f"{r['heading']} · " if r["heading"] else "") + f"p. {r['page']}\n\n"
            self.text.setPlainText(head + r["text"])

    def activate(self, i):
        if getattr(self, "mode", "") == "names":
            it = self.table.item(i, 0)
            if it:
                self.set_query(it.text())
        elif 0 <= i < len(self.rows):
            r = self.rows[i]
            self.openPdf.emit(r["id"], r["page"] or 1, r["text"])

    def menu(self, pos):
        i = self._row()
        if getattr(self, "mode", "") != "results" or not (0 <= i < len(self.rows)):
            return
        r = self.rows[i]
        m = QMenu(self)
        m.addAction("Show in the PDF", lambda: self.openPdf.emit(r["id"], r["page"] or 1, r["text"]))
        m.addAction("Show paper in library", lambda: self.selectItem.emit(r["id"]))
        m.addAction("Copy text", lambda: (QGuiApplication.clipboard().setText(r["text"]), self.status.emit("Copied")))
        m.exec(self.table.viewport().mapToGlobal(pos))
