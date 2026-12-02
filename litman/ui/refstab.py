"""References tab: every reference of one paper, with DOI, free-PDF download and links."""
import re

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QMenu, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .widgets import run_bg

TAG = re.compile(r"<[^>]+>")
COLS = ["#", "", "Authors", "Year", "Title", "Journal", "DOI"]
SORT = Qt.UserRole + 1


class SortItem(QTableWidgetItem):
    """Sorts by a key kept with the cell (reference numbers sort 1, 2, 10, not 1, 10, 2)."""

    def __lt__(self, other):
        a, b = self.data(SORT), other.data(SORT)
        if a is None or b is None:
            return super().__lt__(other)
        return a < b


class ReferencesTab(QWidget):
    selectItem = Signal(int)
    status = Signal(str)
    changed = Signal()
    locate = Signal(str)            # a reference entry's text, to find in the paper's PDF

    def __init__(self, api, item_id, name, parent=None, compact=False):
        super().__init__(parent)
        self.api, self.item_id, self.name = api, item_id, name
        self.compact = compact
        self.can_locate = False
        self.rows = []
        self.tries = 0
        self.busy = False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("pdfBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(12, 6, 12, 6)
        t = QLabel("References" if compact else f"References · {name}")
        t.setObjectName("listTitle")
        h.addWidget(t)
        self.summary = QLabel("Loading…")
        self.summary.setObjectName("metaLabel")
        if not compact:
            h.addWidget(self.summary)
        h.addStretch(1)
        self.dl_all = QPushButton("Download free PDFs")
        self.dl_all.clicked.connect(self.download_all)
        h.addWidget(self.dl_all)
        self.copy_all = QPushButton("Copy all DOIs")
        self.copy_all.clicked.connect(self.copy_dois)
        h.addWidget(self.copy_all)
        self.from_pdf = QPushButton("Read from PDF")
        self.from_pdf.setVisible(False)
        self.from_pdf.clicked.connect(self.read_pdf)
        h.addWidget(self.from_pdf)
        rb = QPushButton("Refresh")
        rb.clicked.connect(self.reload)
        h.addWidget(rb)
        if compact:
            self.dl_all.setText("Get free PDFs")
            self.copy_all.setText("Copy DOIs")
        v.addWidget(bar)
        if compact:
            sw = QWidget()
            sw.setObjectName("pdfBar")
            sl = QHBoxLayout(sw)
            sl.setContentsMargins(12, 0, 12, 6)
            self.summary.setWordWrap(True)
            sl.addWidget(self.summary)
            v.addWidget(sw)

        self.table = QTableWidget(0, len(COLS))
        self.table.setObjectName("itemsTable")
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSortingEnabled(True)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        for col, w in ((0, 64 if compact else 90), (1, 84 if compact else 96), (2, 120 if compact else 150), (3, 46),
                       (5, 170), (6, 210)):
            hh.resizeSection(col, w)
        if compact:
            self.table.setColumnHidden(5, True)
            self.table.setColumnHidden(6, True)
        hh.setSortIndicator(0, Qt.AscendingOrder)
        self.table.doubleClicked.connect(lambda idx: self.activate(self._row_at(idx.row())))
        self.table.clicked.connect(self._clicked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        v.addWidget(self.table, 1)
        self.timer = QTimer(self, singleShot=True, interval=3000)
        self.timer.timeout.connect(self.reload)
        self.reload()

    # ------------------------------------------------------------------ loading
    def reload(self):
        run_bg(self.api.get, f"/api/items/{self.item_id}/references", on_done=self.fill,
               on_error=lambda m: self.summary.setText(m))

    def fill(self, res):
        self.rows = res["refs"]
        self.proxy = res.get("proxy", "")
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            self._set_row(i, r)
        self.table.setSortingEnabled(True)
        n = len(self.rows)
        with_doi = sum(1 for r in self.rows if r.get("doi"))
        free = sum(1 for r in self.rows if r.get("oa_pdf") and not r.get("item_id"))
        have = sum(1 for r in self.rows if r.get("item_id"))
        if n:
            parts = [f"{n} references", f"{with_doi} with DOI", f"{have} in library", f"{free} free PDFs to get"]
            if res.get("source") and res["source"] != "OpenAlex":
                parts.append(f"from {res['source']}")
            if res.get("pending"):
                parts.append(f"{res['pending']} still loading")
            self.summary.setText("  ·  ".join(parts))
        elif res.get("state") in ("searching", "waiting"):
            self.summary.setText("Looking for the reference list…")
        else:
            self.summary.setText("No reference list found online")
        self.dl_all.setEnabled(free > 0 and not self.busy)
        base = "Get free PDFs" if self.compact else "Download free PDFs"
        self.dl_all.setText(f"{base} ({free})" if free else base)
        self.copy_all.setEnabled(with_doi > 0)
        self.from_pdf.setVisible(n == 0 and res.get("state") == "none")
        if (res.get("pending") or res.get("state") in ("searching", "waiting")) and self.tries < 40:
            self.tries += 1
            self.timer.start()

    def _set_row(self, i, r):
        clean = TAG.sub("", r.get("title") or r.get("unstructured") or ("Loading…" if r.get("pending") else ""))
        if r.get("item_id"):
            st, color = "In library", "#0f766e"
        elif r.get("oa_pdf"):
            st, color = "Free PDF", "#2563eb"
        elif r.get("pending"):
            st, color = "", None
        elif not r.get("doi"):
            st, color = "No DOI", "#9a9e9a"
        else:
            st, color = "", None
        if r.get("_state"):
            st, color = r["_state"], "#b45309"
        idx = self.rows.index(r)
        label = r.get("label", "")
        if r.get("num") and not self.compact:
            label = f"[{r['num']}]"
        elif r.get("num"):
            label = str(r["num"])
        vals = [label, st, r.get("authors", ""), str(r.get("year") or ""), clean, r.get("journal", ""), r.get("doi", "")]
        for c, val in enumerate(vals):
            it = SortItem(val) if c == 0 else QTableWidgetItem(val)
            it.setData(Qt.UserRole, idx)
            if c == 0:
                pos = r.get("pos")
                it.setData(SORT, (0, r["num"], 0) if r.get("num") else (1, pos, 0) if pos is not None else (2, idx, 0))
                if self.can_locate and r.get("ref_text"):
                    it.setForeground(QBrush(QColor("#2563eb")))
                    it.setToolTip("Show in the PDF")
            if c == 1 and color:
                it.setForeground(QBrush(QColor(color)))
            if c == 4:
                it.setToolTip(clean if not r.get("unstructured") or r.get("title") else r["unstructured"])
            self.table.setItem(i, c, it)

    def _row_at(self, view_row):
        it = self.table.item(view_row, 0)
        return self.rows[it.data(Qt.UserRole)] if it else None

    def _view_row_of(self, r):
        idx = self.rows.index(r)
        for vr in range(self.table.rowCount()):
            it = self.table.item(vr, 0)
            if it and it.data(Qt.UserRole) == idx:
                return vr
        return -1

    def _mark(self, r, text):
        r["_state"] = text
        vr = self._view_row_of(r)
        if vr >= 0:
            self.table.setSortingEnabled(False)
            self._set_row(vr, r)
            self.table.setSortingEnabled(True)

    # ------------------------------------------------------------------ actions
    def _clicked(self, idx):
        if idx.column() == 0 and self.can_locate:
            r = self._row_at(idx.row())
            if r and r.get("ref_text"):
                self.locate.emit(r["ref_text"])

    def set_can_locate(self, on):
        self.can_locate = on
        self.table.setSortingEnabled(False)
        for vr in range(self.table.rowCount()):
            r = self._row_at(vr)
            if r:
                self._set_row(vr, r)
        self.table.setSortingEnabled(True)

    def activate(self, r):
        if not r:
            return
        if r.get("item_id"):
            self.selectItem.emit(r["item_id"])
        else:
            self.open_page(r)

    def open_page(self, r):
        body = {k: r.get(k, "") for k in ("doi", "oa_landing", "pmid", "title")}
        if not body["title"]:
            body["title"] = r.get("unstructured", "")[:200]
        run_bg(self.api.post, "/api/references/url", body,
               on_done=lambda res: QDesktopServices.openUrl(QUrl(res["url"])), on_error=self.status.emit)

    def download(self, r, after=None):
        self._mark(r, "Downloading…")
        body = {k: r.get(k, "") for k in ("doi", "oa_id", "oa_pdf", "pmcid")}

        def done(res):
            st = res.get("status")
            if st in ("added", "in_library"):
                r["item_id"] = res.get("item_id")
                r["_state"] = ""
                self._mark(r, "Added" if st == "added" else "In library")
                self.changed.emit()
            elif st == "queued":
                self._mark(r, "Sent to Inbox")
                self.changed.emit()
            else:
                self._mark(r, "No free PDF")
                if after is None:
                    self.open_page(r)
            if after:
                after(st)

        def fail(m):
            self._mark(r, "Failed")
            self.status.emit(m)
            if after:
                after("failed")
        run_bg(self.api.post, "/api/references/download", body, on_done=done, on_error=fail)

    def download_all(self):
        todo = [r for r in self.rows if r.get("oa_pdf") and not r.get("item_id")]
        if not todo:
            return
        self.busy = True
        self.dl_all.setEnabled(False)
        stats = {"added": 0, "other": 0}

        def step(prev=None):
            if prev is not None:
                stats["added" if prev in ("added", "queued", "in_library") else "other"] += 1
            if not todo:
                self.busy = False
                self.status.emit(f"Downloaded {stats['added']} PDFs" +
                                 (f"; {stats['other']} could not be downloaded" if stats["other"] else ""))
                self.reload()
                return
            self.download(todo.pop(0), after=step)
        step()

    def copy_dois(self, rows=None):
        rows = rows if rows is not None else self.rows
        dois = [r["doi"] for r in rows if r.get("doi")]
        QGuiApplication.clipboard().setText("\n".join(dois))
        self.status.emit(f"Copied {len(dois)} DOI{'s' if len(dois) != 1 else ''}")

    def read_pdf(self):
        self.summary.setText("Reading the reference list from the PDF…")
        self.from_pdf.setEnabled(False)
        run_bg(self.api.post, f"/api/items/{self.item_id}/references/from_pdf", timeout=600,
               on_done=lambda res: (self.from_pdf.setEnabled(True), self.fill(res)),
               on_error=lambda m: (self.from_pdf.setEnabled(True), self.summary.setText(m)))

    def menu(self, pos):
        sel = sorted({i.row() for i in self.table.selectedIndexes()})
        rows = [self._row_at(vr) for vr in sel if self._row_at(vr)]
        if not rows:
            return
        r = rows[0]
        m = QMenu(self)
        if len(rows) == 1:
            if self.can_locate and r.get("ref_text"):
                m.addAction("Show in the PDF", lambda: self.locate.emit(r["ref_text"]))
            if r.get("item_id"):
                m.addAction("Show in library", lambda: self.selectItem.emit(r["item_id"]))
            elif r.get("doi") or r.get("oa_id"):
                m.addAction("Download PDF", lambda: self.download(r))
            m.addAction("Open publisher page" + (" (library proxy)" if self.proxy and r.get("doi") else ""),
                        lambda: self.open_page(r))
            if r.get("pmid"):
                m.addAction("Open in PubMed", lambda: QDesktopServices.openUrl(QUrl(f"https://pubmed.ncbi.nlm.nih.gov/{r['pmid']}/")))
            title = TAG.sub("", r.get("title") or r.get("unstructured") or "")
            if title:
                m.addAction("Search Google Scholar", lambda: QDesktopServices.openUrl(
                    QUrl("https://scholar.google.com/scholar?q=" + QUrl.toPercentEncoding(title[:250]).data().decode())))
        else:
            free = [x for x in rows if x.get("oa_pdf") and not x.get("item_id")]
            if free:
                m.addAction(f"Download {len(free)} free PDFs", lambda: self._download_some(free))
        if any(x.get("doi") for x in rows):
            m.addAction("Copy DOI" + ("s" if len(rows) > 1 else ""), lambda: self.copy_dois(rows))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _download_some(self, rows):
        todo = list(rows)

        def step(_=None):
            if todo:
                self.download(todo.pop(0), after=step)
        step()
