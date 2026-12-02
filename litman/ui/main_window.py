"""Main window."""
import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import (QAbstractTableModel, QByteArray, QItemSelectionModel, QMimeData, QModelIndex, Qt,
                            QTimer, QUrl, Signal, QSize)
from PySide6.QtGui import QAction, QFont, QKeySequence, QShortcut, QDesktopServices, QColor, QBrush
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QPushButton, QScrollArea, QSplitter, QStackedWidget, QTableView, QTabWidget,
                               QToolBar, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
                               QCheckBox, QSizePolicy, QStyle)

from .api import ApiError
from .detail import DetailPanel, show_in_folder
from .dialogs import AddIdsDialog, HelpDialog, SettingsDialog
from .pdfview import PdfTab
from .widgets import app_icon, dot_icon, pdf_icon, run_bg

ITEMS_MIME = "application/x-litman-items"
TAG_RE = re.compile(r"<[^>]+>")
GROUP_MIME = "application/x-litman-group"
VIEWS = [("all", "All items"), ("inbox", "Inbox"), ("unfiled", "Unfiled"), ("nopdf", "No PDF"),
         ("unverified", "Not checked"), ("unrecognized", "Not recognized")]
EXPORTS = [("ris", "RIS"), ("bibtex", "BibTeX"), ("endnote", "EndNote XML"), ("csljson", "CSL-JSON")]
EXT = {"ris": "ris", "bibtex": "bib", "endnote": "xml", "csljson": "json"}


# ====================================================================== items model

class ItemsModel(QAbstractTableModel):
    COLS = [("title", "Title"), ("authors", "Authors"), ("year", "Year"), ("journal", "Journal"),
            ("cites_in", "Cites"), ("cited_in", "Cited by"), ("pdf", ""), ("added", "Added")]
    SORT_KEYS = ["title", "author", "year", "journal", "cites", "cited", None, "added"]
    context = "library"

    def __init__(self):
        super().__init__()
        self.rows = []
        self.pdf_icon = pdf_icon()
        self.new_icon = dot_icon()
        self.bold = QFont()
        self.bold.setBold(True)

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.COLS)

    def headerData(self, s, o, role=Qt.DisplayRole):
        if o == Qt.Horizontal and role == Qt.DisplayRole:
            return self.COLS[s][1]
        return None

    def data(self, idx, role=Qt.DisplayRole):
        r = self.rows[idx.row()]
        col = self.COLS[idx.column()][0]
        if role == Qt.DisplayRole:
            if col == "added":
                return time.strftime("%Y-%m-%d", time.localtime(r["date_added"] or 0))
            if col == "pdf":
                return f"+{r['n_supp']}" if r.get("n_supp") else None
            if col in ("cites_in", "cited_in"):
                return r.get(col) or ""
            if col == "title":
                return TAG_RE.sub("", r["title"] or "")
            return r.get(col, "")
        if role == Qt.DecorationRole:
            if col == "pdf" and r["has_pdf"]:
                return self.pdf_icon
            if col == "title" and r["inbox"]:
                return self.new_icon
        if role == Qt.ToolTipRole and col == "title":
            return TAG_RE.sub("", r["title"] or "")
        if role == Qt.ToolTipRole and col == "pdf" and r.get("n_supp"):
            return f"PDF + {r['n_supp']} supplementary file{'s' if r['n_supp'] > 1 else ''}"
        if role == Qt.ToolTipRole and col == "cites_in":
            return f"Papers in {self.context} this paper cites"
        if role == Qt.ToolTipRole and col == "cited_in":
            return f"Papers in {self.context} that cite this paper"
        if role == Qt.FontRole and r["inbox"] and col == "title":
            return self.bold
        if role == Qt.TextAlignmentRole and col in ("year", "pdf", "cites_in", "cited_in"):
            return Qt.AlignCenter
        if role == Qt.UserRole:
            return r["id"]
        return None

    def flags(self, idx):
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled

    def mimeTypes(self):
        return [ITEMS_MIME]

    def mimeData(self, idxs):
        ids = sorted({self.rows[i.row()]["id"] for i in idxs})
        m = QMimeData()
        m.setData(ITEMS_MIME, QByteArray(json.dumps(ids).encode()))
        return m

    def supportedDragActions(self):
        return Qt.CopyAction | Qt.LinkAction


# ====================================================================== side tree

class SideTree(QTreeWidget):
    itemsDropped = Signal(list, int)      # item ids, collection id
    itemsDroppedLab = Signal(list, int)   # item ids, lab id
    groupMoved = Signal(int, object)      # group id, new parent id or None

    def __init__(self):
        super().__init__()
        self.setHeaderHidden(True)
        self.setColumnCount(2)
        self.setRootIsDecorated(True)
        self.setIndentation(14)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.setObjectName("sideTree")
        self.setFrameShape(QTreeWidget.NoFrame)

    def mimeTypes(self):
        return [GROUP_MIME, ITEMS_MIME]

    def mimeData(self, items):
        it = items[0]
        d = it.data(0, Qt.UserRole) or {}
        m = QMimeData()
        if d.get("kind") == "group":
            m.setData(GROUP_MIME, QByteArray(str(d["id"]).encode()))
        return m

    def _target(self, e):
        it = self.itemAt(e.position().toPoint())
        return it, (it.data(0, Qt.UserRole) or {}) if it else {}

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(ITEMS_MIME) or e.mimeData().hasFormat(GROUP_MIME):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        it, d = self._target(e)
        ok = False
        if e.mimeData().hasFormat(ITEMS_MIME):
            ok = d.get("kind") in ("group", "lab")
        elif e.mimeData().hasFormat(GROUP_MIME):
            ok = d.get("kind") in ("group", "groups")
        if ok:
            self.setCurrentItem(it, 0, QItemSelectionModel.NoUpdate)
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        it, d = self._target(e)
        if e.mimeData().hasFormat(ITEMS_MIME) and d.get("kind") in ("group", "lab"):
            ids = json.loads(bytes(e.mimeData().data(ITEMS_MIME)).decode())
            (self.itemsDropped if d["kind"] == "group" else self.itemsDroppedLab).emit(ids, d["id"])
            e.acceptProposedAction()
        elif e.mimeData().hasFormat(GROUP_MIME) and d.get("kind") in ("group", "groups"):
            gid = int(bytes(e.mimeData().data(GROUP_MIME)).decode())
            parent = d.get("id") if d.get("kind") == "group" else None
            if parent != gid:
                self.groupMoved.emit(gid, parent)
            e.acceptProposedAction()
        else:
            e.ignore()


# ====================================================================== main window

class MainWindow(QMainWindow):
    def __init__(self, api, client_cfg, hosting=True):
        super().__init__()
        self.api = api
        self.client_cfg = client_cfg
        self.hosting = hosting
        self.view = "all"
        self.collection = None
        self.lab = None
        self.labs = []
        self.tag = None
        self.sort, self.order = "added", "desc"
        self.groups = []
        self.last_changed = None
        self.loading = False
        self.reload_pending = False
        self.pdf_tabs = {}
        self.cache_dir = Path(tempfile.gettempdir()) / "litman-pdf"
        self.setWindowTitle("LitManager")
        self.setWindowIcon(app_icon())
        self.resize(1440, 880)
        self.setAcceptDrops(True)
        from .widgets import lab_icon
        self.lab_icon = lab_icon()

        self._build_menu()
        self._build_toolbar()
        self._build_body()
        self.statusBar().setSizeGripEnabled(True)
        self.activity = QLabel("")
        self.activity.setObjectName("activity")
        self.statusBar().addPermanentWidget(self.activity)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(2000)
        self._closing = False
        self.commandsArrived.connect(self.handle_commands)
        self._listen_for_commands()
        self.search_timer = QTimer(self, singleShot=True, interval=300)
        self.search_timer.timeout.connect(self.reload_items)

        self.reload_all()

    # ------------------------------------------------------------------ building
    def _build_menu(self):
        mb = self.menuBar()
        f = mb.addMenu("&File")
        self.act_add_pdf = f.addAction("Add files…", self.add_pdfs, QKeySequence("Ctrl+O"))
        f.addAction("Add by DOI or PMID…", self.add_ids, QKeySequence("Ctrl+Shift+N"))
        f.addAction("Import library file…", self.import_file)
        f.addSeparator()
        exp = f.addMenu("Export current list")
        for key, label in EXPORTS:
            exp.addAction(label, lambda k=key: self.export(k, scope="list"))
        f.addSeparator()
        f.addAction("Settings…", self.settings, QKeySequence("Ctrl+,"))
        f.addSeparator()
        f.addAction("Close window", self.close, QKeySequence("Ctrl+W"))
        f.addAction("Quit LitManager", self.quit_app, QKeySequence("Ctrl+Q"))
        e = mb.addMenu("&Edit")
        e.addAction("Select all", lambda: self.table.selectAll(), QKeySequence.SelectAll)
        e.addAction("Find", lambda: (self.search.setFocus(), self.search.selectAll()), QKeySequence.Find)
        e.addSeparator()
        e.addAction("New collection…", lambda: self.new_group(None), QKeySequence("Ctrl+Shift+G"))
        e.addAction("Delete selected papers…", self.delete_selected)
        v = mb.addMenu("&View")
        self.act_auto = v.addAction("Show automatic tags")
        self.act_auto.setCheckable(True)
        self.act_auto.toggled.connect(lambda _: self.load_tags())
        self.act_labs_all = v.addAction("Show all labs")
        self.act_labs_all.setCheckable(True)
        self.act_labs_all.toggled.connect(lambda _: self.load_tree())
        v.addAction("Methods", lambda: self.open_methods(""), QKeySequence("Ctrl+M"))
        v.addAction("Refresh", self.reload_all, QKeySequence("F5"))
        h = mb.addMenu("&Help")
        h.addAction("Help", lambda: HelpDialog(self).exec(), QKeySequence("F1"))
        h.addAction("Activity log", self.show_log)
        from ..version import UPDATE_REPO, VERSION
        if UPDATE_REPO:
            from .updates import check_now
            h.addSeparator()
            h.addAction("Check for updates…", lambda: check_now(self))
        h.addSeparator()
        ver = h.addAction(f"LitManager {VERSION}")
        ver.setEnabled(False)

    def _build_toolbar(self):
        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setObjectName("mainToolbar")
        tb.setIconSize(QSize(18, 18))
        self.addToolBar(tb)
        add = QToolButton()
        add.setText("Add")
        add.setObjectName("primaryButton")
        add.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(add)
        m.addAction("Files…", self.add_pdfs)
        m.addAction("DOI or PMID…", self.add_ids)
        m.addAction("Import library file…", self.import_file)
        add.setMenu(m)
        tb.addWidget(add)
        tb.addSeparator()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(360)
        self.search.setMaximumWidth(620)
        self.search.textChanged.connect(lambda _: self.search_timer.start())
        tb.addWidget(self.search)
        self.scope = QComboBox()
        self.scope.addItem("Everything", "all")
        self.scope.addItem("Title, author, journal", "basic")
        self.scope.addItem("Methods", "methods")
        self.scope.currentIndexChanged.connect(self._scope_changed)
        self.search.returnPressed.connect(lambda: self.scope.currentData() == "methods" and self.open_methods(self.search.text()))
        tb.addWidget(self.scope)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        exp = QToolButton()
        exp.setText("Export")
        exp.setPopupMode(QToolButton.InstantPopup)
        em = QMenu(exp)
        for key, label in EXPORTS:
            em.addAction(label, lambda k=key: self.export(k, scope="auto"))
        exp.setMenu(em)
        tb.addWidget(exp)

    def _build_body(self):
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.setCentralWidget(self.tabs)

        main = QSplitter(Qt.Horizontal)
        main.setObjectName("mainSplit")
        main.setChildrenCollapsible(False)

        # left: tree + tags
        left = QSplitter(Qt.Vertical)
        left.setObjectName("leftPane")
        self.tree = SideTree()
        self.tree.itemClicked.connect(self.tree_clicked)
        self.tree.currentItemChanged.connect(lambda cur, _p: cur and self.tree_clicked(cur))
        self.tree.itemsDropped.connect(self.drop_to_group)
        self.tree.itemsDroppedLab.connect(self.drop_to_lab)
        self.tree.groupMoved.connect(self.move_group)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.tree_menu)
        left.addWidget(self.tree)
        tagw = QWidget()
        tagw.setObjectName("tagPane")
        tl = QVBoxLayout(tagw)
        tl.setContentsMargins(6, 6, 6, 6)
        tl.setSpacing(4)
        th = QLabel("TAGS")
        th.setObjectName("paneHead")
        tl.addWidget(th)
        self.tag_filter = QLineEdit()
        self.tag_filter.setPlaceholderText("Filter tags")
        self.tag_filter.setClearButtonEnabled(True)
        self.tag_filter.textChanged.connect(self._filter_tags)
        tl.addWidget(self.tag_filter)
        self.tag_list = QListWidget()
        self.tag_list.setObjectName("tagList")
        self.tag_list.itemClicked.connect(self.tag_clicked)
        tl.addWidget(self.tag_list, 1)
        left.addWidget(tagw)
        left.setSizes([560, 260])
        main.addWidget(left)

        # center: list / not recognized
        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        head = QWidget()
        head.setObjectName("listHead")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 6, 12, 6)
        self.list_title = QLabel("All items")
        self.list_title.setObjectName("listTitle")
        hl.addWidget(self.list_title)
        self.list_count = QLabel("")
        self.list_count.setObjectName("metaLabel")
        hl.addWidget(self.list_count)
        self.list_sub = QLabel("")
        self.list_sub.setObjectName("metaLabel")
        hl.addWidget(self.list_sub)
        hl.addStretch(1)
        self.map_btn = QPushButton("Citation map")
        self.map_btn.setVisible(False)
        self.map_btn.clicked.connect(self.open_map)
        hl.addWidget(self.map_btn)
        self.sel_label = QLabel("")
        self.sel_label.setObjectName("metaLabel")
        hl.addWidget(self.sel_label)
        cl.addWidget(head)
        self.stack = QStackedWidget()
        self.model = ItemsModel()
        self.table = QTableView()
        self.table.setObjectName("itemsTable")
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setDragEnabled(True)
        self.table.setDragDropMode(QAbstractItemView.DragOnly)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setSectionsClickable(True)
        hh.setSortIndicatorShown(True)
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, w in ((1, 140), (2, 50), (3, 150), (4, 54), (5, 62), (6, 58), (7, 88)):
            hh.resizeSection(col, w)
        hh.setSectionResizeMode(6, QHeaderView.Fixed)
        hh.sectionClicked.connect(self.header_clicked)
        hh.setSortIndicator(7, Qt.DescendingOrder)
        self.table.selectionModel().selectionChanged.connect(self.selection_changed)
        self.table.doubleClicked.connect(lambda idx: self.open_pdf(self.model.rows[idx.row()]["id"]))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.table_menu)
        QShortcut(QKeySequence.Delete, self.table, activated=self.delete_selected)
        QShortcut(QKeySequence(Qt.Key_Return), self.table, activated=self._open_current)
        self.stack.addWidget(self.table)
        self.empty = QLabel("")
        self.empty.setObjectName("emptyLabel")
        self.empty.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(self.empty)
        self.unrec_area = QScrollArea()
        self.unrec_area.setWidgetResizable(True)
        self.unrec_area.setObjectName("unrecArea")
        self.stack.addWidget(self.unrec_area)
        cl.addWidget(self.stack, 1)
        main.addWidget(center)

        # right: details
        self.detail = DetailPanel(self.api)
        self.detail.itemChanged.connect(self.on_item_changed)
        self.detail.openPdf.connect(self.open_pdf)
        self.detail.status.connect(self.flash)
        self.detail.jumpTo.connect(self.jump_to)
        self.detail.openFile.connect(self.open_attachment)
        self.detail.navigate.connect(self.navigate_to)
        self.detail.openRefs.connect(self.open_refs)
        main.addWidget(self.detail)
        main.setStretchFactor(0, 0)
        main.setStretchFactor(1, 1)
        main.setStretchFactor(2, 0)
        main.setSizes([230, 820, 390])
        self.tabs.addTab(main, "Library")
        self.tabs.tabBar().setTabButton(0, self.tabs.tabBar().ButtonPosition.RightSide, None)
        self.tabs.tabBar().setTabButton(0, self.tabs.tabBar().ButtonPosition.LeftSide, None)

    # ------------------------------------------------------------------ loading
    def flash(self, msg, ms=6000):
        self.statusBar().showMessage(msg, ms)

    def error(self, msg):
        self.flash(msg, 10000)

    def reload_all(self):
        self.load_tree()
        self.load_tags()
        self.reload_items()

    def load_tree(self):
        def done(res):
            status, groups, labs, all_labs = res
            self.groups = groups
            self.labs = labs
            self.detail.set_groups(groups)
            self.detail.set_labs(all_labs)
            self._fill_tree(status, groups)
        show_all = 1 if self.act_labs_all.isChecked() else 0
        run_bg(lambda: (self.api.get("/api/status"), self.api.get("/api/collections"),
                        self.api.get("/api/labs", all=show_all), self.api.get("/api/labs", all=1)),
               on_done=done, on_error=self.error)

    def _fill_tree(self, status, groups):
        counts = status["counts"]
        sel = (self.view, self.collection)
        expanded = set()
        it = self.tree.invisibleRootItem()

        def walk(node):
            for i in range(node.childCount()):
                ch = node.child(i)
                d = ch.data(0, Qt.UserRole) or {}
                if ch.isExpanded() and d.get("kind") == "group":
                    expanded.add(d["id"])
                walk(ch)
        walk(it)
        first_time = self.tree.topLevelItemCount() == 0
        self.tree.blockSignals(True)
        self.tree.clear()
        self.view_items = {}
        for key, label in VIEWS:
            n = counts.get(key, 0)
            if key in ("nopdf", "unverified", "unrecognized") and not n and key != self.view:
                continue
            ti = QTreeWidgetItem([label, str(n) if n or key in ("all", "inbox") else ""])
            ti.setData(0, Qt.UserRole, {"kind": "view", "view": key})
            ti.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            ti.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if key == "unrecognized" and n:
                ti.setForeground(1, QBrush(QColor("#b45309")))
            if key == "inbox" and n:
                f = ti.font(0)
                f.setBold(True)
                ti.setFont(0, f)
                ti.setFont(1, f)
            self.tree.addTopLevelItem(ti)
            self.view_items[key] = ti
        gh = QTreeWidgetItem(["COLLECTIONS", ""])
        gh.setData(0, Qt.UserRole, {"kind": "groups"})
        gh.setFlags(Qt.ItemIsEnabled | Qt.ItemIsDropEnabled)
        f = gh.font(0)
        f.setPointSizeF(f.pointSizeF() * 0.85)
        f.setBold(True)
        gh.setFont(0, f)
        gh.setForeground(0, QBrush(self.palette().placeholderText().color()))
        self.tree.addTopLevelItem(gh)
        nodes = {}
        for g in groups:
            ti = QTreeWidgetItem([g["name"], str(g["n"]) if g["n"] else ""])
            ti.setData(0, Qt.UserRole, {"kind": "group", "id": g["id"]})
            ti.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            ti.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled)
            ti.setIcon(0, self.style().standardIcon(QStyle.SP_DirIcon))
            nodes[g["id"]] = ti
        for g in groups:
            parent = nodes.get(g["parent_id"]) or gh
            parent.addChild(nodes[g["id"]])
        gh.setExpanded(True)
        for gid, ti in nodes.items():
            ti.setExpanded(gid in expanded or first_time)
        # labs
        lh = QTreeWidgetItem(["LABS", ""])
        lh.setData(0, Qt.UserRole, {"kind": "labs"})
        lh.setFlags(Qt.ItemIsEnabled)
        lh.setFont(0, f)
        lh.setForeground(0, QBrush(self.palette().placeholderText().color()))
        self.tree.addTopLevelItem(lh)
        lab_nodes = {}
        for lab in sorted(self.labs, key=lambda l: (-l["n"], l["name"].lower())):
            ti = QTreeWidgetItem([lab["name"], str(lab["n"])])
            ti.setData(0, Qt.UserRole, {"kind": "lab", "id": lab["id"]})
            ti.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            ti.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDropEnabled)
            ti.setIcon(0, self.lab_icon)
            tip = lab["name"] + (f"\n{lab['institution']}" if lab.get("institution") else "")
            ti.setToolTip(0, tip + ("\n(hidden)" if lab.get("hidden") else ""))
            if lab.get("hidden"):
                ti.setForeground(0, QBrush(self.palette().placeholderText().color()))
            lh.addChild(ti)
            lab_nodes[lab["id"]] = ti
        lh.setExpanded(True)
        target = None
        if self.lab is not None and self.lab in lab_nodes:
            target = lab_nodes[self.lab]
        elif sel[1] is not None and sel[1] in nodes:
            target = nodes[sel[1]]
        elif sel[1] is None and self.lab is None and self.tag is None:
            target = self.view_items.get(sel[0])
        if target:
            self.tree.setCurrentItem(target)
        self.tree.blockSignals(False)
        self.last_changed = status.get("changed")
        self._update_activity(status)

    def load_tags(self):
        run_bg(self.api.get, "/api/tags", auto=1 if self.act_auto.isChecked() else 0,
               on_done=self._fill_tags, on_error=self.error)

    def _fill_tags(self, tags):
        self.tag_list.blockSignals(True)
        self.tag_list.clear()
        for t in tags:
            li = QListWidgetItem(f"{t['tag']}  ({t['n']})")
            li.setData(Qt.UserRole, t["tag"])
            if t.get("auto"):
                li.setForeground(QBrush(self.palette().placeholderText().color()))
            self.tag_list.addItem(li)
            if t["tag"] == self.tag:
                li.setSelected(True)
        self.tag_list.blockSignals(False)
        self._filter_tags(self.tag_filter.text())

    def _filter_tags(self, text):
        t = text.lower().strip()
        for i in range(self.tag_list.count()):
            li = self.tag_list.item(i)
            li.setHidden(bool(t) and t not in li.data(Qt.UserRole).lower())

    def reload_items(self):
        if self.view == "unrecognized":
            self.load_unrecognized()
            return
        if self.loading:
            self.reload_pending = True
            return
        self.loading = True
        methods = self.scope.currentData() == "methods"
        params = dict(view=self.view, collection=self.collection, lab=self.lab, tag=self.tag,
                      q="" if methods else self.search.text().strip(),
                      scope="all" if methods else self.scope.currentData(), sort=self.sort, order=self.order)
        keep = set(self.selected_ids())
        run_bg(self.api.get, "/api/items", **params, on_done=lambda rows: self._show_rows(rows, keep),
               on_error=self._load_failed)

    def _load_failed(self, m):
        self.loading = False
        self.error(m)

    def _show_rows(self, rows, keep):
        self.loading = False
        current = self.selected_ids()
        self.model.set_rows(rows)
        self.list_count.setText(f"{len(rows)}")
        if not rows:
            self.empty.setText("No matches" if self.search.text().strip() else "Empty")
            self.stack.setCurrentWidget(self.empty)
        else:
            self.stack.setCurrentWidget(self.table)
        want = keep or set(current)
        if want:
            sm = self.table.selectionModel()
            first = None
            for i, r in enumerate(rows):
                if r["id"] in want:
                    sm.select(self.model.index(i, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
                    first = first if first is not None else i
            if first is not None:
                self.table.scrollTo(self.model.index(first, 0))
        self.selection_changed()
        if self.reload_pending:
            self.reload_pending = False
            self.reload_items()

    # ------------------------------------------------------------------ polling
    def handle_commands(self, cmds):
        for cmd in cmds or []:
            if cmd.get("action") == "open_pdf":
                try:
                    iid = int(cmd.get("item_id"))
                except (TypeError, ValueError):
                    continue
                self.open_pdf(iid, page=cmd.get("page"), find=cmd.get("find", ""))
                self.show_and_raise()
            elif cmd.get("action") == "show_item":
                try:
                    self.jump_to(int(cmd.get("item_id")))
                    self.show_and_raise()
                except (TypeError, ValueError):
                    pass

    def show_and_raise(self):
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized | Qt.WindowActive)
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32":
            # Windows only lets a program take the front when the one in front allows it;
            # the Word add-in does that just before it sends the command.
            try:
                import ctypes
                u = ctypes.windll.user32
                hwnd = int(self.winId())
                if u.IsIconic(hwnd):
                    u.ShowWindow(hwnd, 9)                # SW_RESTORE
                u.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def _listen_for_commands(self):
        """Commands from Word arrive at once instead of with the next status check."""
        def loop():
            while not self._closing:
                try:
                    res = self.api._req("GET", "/api/ui/wait", timeout=30)
                    if res.get("commands"):
                        self.commandsArrived.emit(res["commands"])
                except Exception:
                    time.sleep(3)
        threading.Thread(target=loop, daemon=True, name="ui-commands").start()

    def poll(self):
        def done(s):
            self._update_activity(s)
            if s.get("commands"):
                self.handle_commands(s["commands"])
            if self.last_changed is not None and s.get("changed") != self.last_changed:
                self.last_changed = s.get("changed")
                self.load_tree()
                self.load_tags()
                if not self.table.state() == QAbstractItemView.DraggingState:
                    self.reload_items()
            self._update_counts(s["counts"])
        run_bg(self.api.get, "/api/status", on_done=done,
               on_error=lambda m: self.activity.setText("Library not reachable"))

    def _update_counts(self, counts):
        for key, ti in getattr(self, "view_items", {}).items():
            n = counts.get(key, 0)
            ti.setText(1, str(n) if n or key in ("all", "inbox") else "")
        if counts.get("unrecognized") and "unrecognized" not in getattr(self, "view_items", {}):
            self.load_tree()

    def _update_activity(self, s):
        if s.get("queue"):
            self.activity.setText(f"Processing {s['queue']}…" + (" · fetching reference details" if s.get("refs_fetching") else ""))
        elif s.get("offline"):
            self.activity.setText("Offline — online lookups paused")
        else:
            self.activity.setText("")

    # ------------------------------------------------------------------ navigation
    def tree_clicked(self, item, _col=0):
        d = item.data(0, Qt.UserRole) or {}
        if d.get("kind") == "view":
            self.view, self.collection = d["view"], None
            self.list_title.setText(item.text(0))
        elif d.get("kind") == "group":
            self.view, self.collection = "all", d["id"]
            self.list_title.setText(item.text(0))
        elif d.get("kind") == "lab":
            self.view, self.collection = "all", None
            self.list_title.setText(item.text(0) + " lab" if not item.text(0).lower().endswith("lab") else item.text(0))
        else:
            return
        self.lab = d["id"] if d.get("kind") == "lab" else None
        self._update_context()
        self.tag = None
        self.tag_list.clearSelection()
        self.reload_items()

    def tag_clicked(self, li):
        tag = li.data(Qt.UserRole)
        if self.tag == tag:
            self.tag = None
            self.tag_list.clearSelection()
        else:
            self.tag = tag
        title = self.tree.currentItem().text(0) if self.tree.currentItem() else "All items"
        self.list_title.setText(f"{title}  ·  {self.tag}" if self.tag else title)
        if self.view == "unrecognized":
            self.view = "all"
        self.reload_items()

    def header_clicked(self, col):
        key = ItemsModel.SORT_KEYS[col]
        if not key:
            return
        if self.sort == key:
            self.order = "asc" if self.order == "desc" else "desc"
        else:
            self.sort = key
            self.order = "asc" if key in ("title", "author", "journal") else "desc"
        self.table.horizontalHeader().setSortIndicator(col, Qt.AscendingOrder if self.order == "asc" else Qt.DescendingOrder)
        self.reload_items()

    def selected_ids(self):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()}) if self.table.selectionModel() else []
        return [self.model.rows[r]["id"] for r in rows if r < len(self.model.rows)]

    def selection_changed(self, *_):
        ids = self.selected_ids()
        self.sel_label.setText(f"{len(ids)} selected" if len(ids) > 1 else "")
        if len(ids) == 1:
            row = next((r for r in self.model.rows if r["id"] == ids[0]), {})
            if not self.detail.item or self.detail.item.get("id") != ids[0] or row.get("snippet") != self.detail.snippet:
                self.detail.load(ids[0], row.get("snippet", ""))
        elif len(ids) > 1:
            self.detail.show_multi(len(ids))
        else:
            self.detail.show_empty()

    def on_item_changed(self, item_id):
        self.reload_items()
        self.load_tree()
        self.load_tags()

    # ------------------------------------------------------------------ context menus
    def table_menu(self, pos):
        ids = self.selected_ids()
        if not ids:
            return
        m = QMenu(self)
        if len(ids) == 1:
            m.addAction("Open PDF", lambda: self.open_pdf(ids[0]))
            m.addAction("Show in folder", lambda: self._show_in_folder(ids[0]))
            m.addAction("References", lambda: self.open_refs(ids[0]))
            m.addSeparator()
        gm = m.addMenu("Add to collection")
        self._group_menu(gm, lambda gid: self.bulk(ids, "add_collection", gid))
        gm.addSeparator()
        gm.addAction("New collection…", lambda: self.new_group(None, ids))
        if self.collection is not None:
            m.addAction("Remove from this collection", lambda: self.bulk(ids, "remove_collection", self.collection))
        lm = m.addMenu("Add to lab")
        for lab in sorted(self.labs, key=lambda l: l["name"].lower()):
            lm.addAction(lab["name"], lambda lid=lab["id"]: self.bulk(ids, "add_lab", lid))
        lm.addSeparator()
        lm.addAction("New lab…", lambda: self.new_lab(ids))
        if self.lab is not None:
            m.addAction("Remove from this lab", lambda: self.bulk(ids, "remove_lab", self.lab))
        m.addAction("Add tag…", lambda: self.tag_selected(ids))
        if any(r["inbox"] for r in self.model.rows if r["id"] in ids):
            m.addAction("Mark reviewed", lambda: self.bulk(ids, "mark_reviewed"))
        m.addAction("Check online", lambda: (self.bulk(ids, "refresh"), self.flash(f"Checking {len(ids)} online…")))
        em = m.addMenu("Export selected")
        for key, label in EXPORTS:
            em.addAction(label, lambda k=key: self.export(k, scope="selected"))
        m.addSeparator()
        m.addAction("Delete…", self.delete_selected)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _group_menu(self, menu, cb, parent=None, exclude=None):
        for g in sorted([g for g in self.groups if g["parent_id"] == parent], key=lambda g: g["name"].lower()):
            if g["id"] == exclude:
                continue
            kids = [x for x in self.groups if x["parent_id"] == g["id"]]
            if kids:
                sub = menu.addMenu(g["name"])
                sub.addAction(f"{g['name']}", lambda gid=g["id"]: cb(gid))
                sub.addSeparator()
                self._group_menu(sub, cb, g["id"], exclude)
            else:
                menu.addAction(g["name"], lambda gid=g["id"]: cb(gid))

    def tree_menu(self, pos):
        it = self.tree.itemAt(pos)
        d = (it.data(0, Qt.UserRole) or {}) if it else {}
        m = QMenu(self)
        if d.get("kind") == "lab":
            self._lab_menu(m, d["id"], it.text(0))
            m.exec(self.tree.viewport().mapToGlobal(pos))
            return
        if d.get("kind") == "group":
            gid = d["id"]
            m.addAction("Citation map", lambda: self.open_map(collection=gid, name=it.text(0)))
            m.addSeparator()
            m.addAction("New subcollection…", lambda: self.new_group(gid))
            m.addAction("Rename…", lambda: self.rename_group(gid, it.text(0)))
            em = m.addMenu("Export collection")
            for key, label in EXPORTS:
                em.addAction(label, lambda k=key: self.export(k, scope="group", group=gid, name=it.text(0)))
            m.addSeparator()
            m.addAction("Move to top level", lambda: self.move_group(gid, None))
            m.addAction("Delete collection…", lambda: self.delete_group(gid, it.text(0)))
        elif d.get("kind") == "labs":
            m.addAction("New lab…", lambda: self.new_lab([]))
            act = m.addAction("Show all labs")
            act.setCheckable(True)
            act.setChecked(self.act_labs_all.isChecked())
            act.toggled.connect(self.act_labs_all.setChecked)
        else:
            m.addAction("New collection…", lambda: self.new_group(None))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ actions
    def bulk(self, ids, action, value=None, after=None):
        run_bg(self.api.post, "/api/items/bulk", {"ids": ids, "action": action, "value": value},
               on_done=lambda _: (self.reload_all(), after and after()), on_error=self.error)

    # ------------------------------------------------------------------ labs
    def drop_to_lab(self, ids, lid):
        name = next((l["name"] for l in self.labs if l["id"] == lid), "lab")
        self.bulk(ids, "add_lab", lid, after=lambda: self.flash(f"Added {len(ids)} to {name}"))

    def new_lab(self, ids):
        name, ok = QInputDialog.getText(self, "New lab", "Lab name (for example the PI):")
        if ok and name.strip():
            run_bg(self.api.post, "/api/labs", {"name": name.strip(), "ids": ids},
                   on_done=lambda _: self.reload_all(), on_error=self.error)

    def _lab_menu(self, m, lid, name):
        lab = next((l for l in self.labs if l["id"] == lid), {})
        m.addAction("Citation map", lambda: self.open_map(lab=lid, name=name))
        m.addSeparator()
        m.addAction("Rename…", lambda: self._rename_lab(lid, name))
        mm = m.addMenu("Merge into")
        for other in sorted(self.labs, key=lambda l: l["name"].lower()):
            if other["id"] != lid:
                mm.addAction(other["name"], lambda o=other: self._merge_lab(lid, name, o))
        if lab.get("pinned"):
            m.addAction("Unpin", lambda: self._lab_patch(lid, {"pinned": 0}))
        else:
            m.addAction("Pin (always show)", lambda: self._lab_patch(lid, {"pinned": 1}))
        if lab.get("hidden"):
            m.addAction("Show", lambda: self._lab_patch(lid, {"hidden": 0}))
        else:
            m.addAction("Hide", lambda: self._lab_patch(lid, {"hidden": 1}))
        em = m.addMenu("Export lab papers")
        for key, label in EXPORTS:
            em.addAction(label, lambda k=key: self._export_lab(k, lid, name))

    def _export_lab(self, fmt, lid, name):
        run_bg(self.api.get, "/api/items", lab=lid, on_done=lambda rows: self.export(
            fmt, scope="lab", group=[r["id"] for r in rows], name=name), on_error=self.error)

    def _lab_patch(self, lid, body):
        run_bg(self.api.patch, f"/api/labs/{lid}", body, on_done=lambda _: self.load_tree(), on_error=self.error)

    def _rename_lab(self, lid, old):
        name, ok = QInputDialog.getText(self, "Rename lab", "Name:", text=old)
        if ok and name.strip() and name.strip() != old:
            self._lab_patch(lid, {"name": name.strip()})

    def _merge_lab(self, lid, name, other):
        if QMessageBox.question(self, "Merge labs", f"Merge “{name}” into “{other['name']}”?\n"
                                "Use this when one PI appears twice (for example after moving institutions).") != QMessageBox.Yes:
            return

        def done(_):
            if self.lab == lid:
                self.lab = other["id"]
            self.reload_all()
        run_bg(self.api.post, f"/api/labs/{lid}/merge", {"into": other["id"]}, on_done=done, on_error=self.error)

    def _context_name(self):
        if self.lab is not None:
            return next((l["name"] for l in self.labs if l["id"] == self.lab), "this lab")
        if self.collection is not None:
            return next((g["name"] for g in self.groups if g["id"] == self.collection), "this collection")
        return ""

    def _update_context(self):
        name = self._context_name()
        self.model.context = name or "your library"
        self.map_btn.setVisible(self.lab is not None or self.collection is not None)
        inst = ""
        if self.lab is not None:
            inst = next((l.get("institution") or "" for l in self.labs if l["id"] == self.lab), "")
        self.list_sub.setText(inst)
        self.detail.set_context(self.lab, self.collection, name)

    def open_map(self, lab=None, collection=None, name=None):
        from .citemap import CitationMap
        if lab is None and collection is None:
            lab, collection, name = self.lab, self.collection, self._context_name()
        key = ("map", lab, collection)
        if key in self.pdf_tabs:
            self.tabs.setCurrentWidget(self.pdf_tabs[key])
            self.pdf_tabs[key].reload()
            return
        tab = CitationMap(self.api, lab=lab, collection=collection, name=name or "")
        tab.selectItem.connect(lambda iid: self.jump_to(iid, lab=lab, collection=collection))
        tab.added.connect(lambda: (self.reload_all(), self.flash("Added to Inbox")))
        tab.status.connect(self.flash)
        idx = self.tabs.addTab(tab, f"Map · {name}")
        self.tabs.setCurrentIndex(idx)
        self.pdf_tabs[key] = tab

    def _scope_changed(self, _i):
        if self.scope.currentData() == "methods":
            self.open_methods(self.search.text())
        elif self.search.text():
            self.reload_items()

    def open_methods(self, query=""):
        from .methodstab import MethodsTab
        key = ("methods",)
        tab = self.pdf_tabs.get(key)
        if tab is None:
            tab = MethodsTab(self.api, self.labs)
            tab.openPdf.connect(lambda iid, page, find: self.open_pdf(iid, page=page, find=find))
            tab.selectItem.connect(lambda iid: self.jump_to(iid))
            tab.status.connect(self.flash)
            self.tabs.addTab(tab, "Methods")
            self.pdf_tabs[key] = tab
        self.tabs.setCurrentWidget(tab)
        if query.strip():
            tab.set_query(query.strip())

    def open_refs(self, item_id):
        """References open beside the paper's PDF; a paper without a PDF gets a tab of its own."""
        self.open_pdf(item_id, show_refs=True, on_fail=lambda _m: self._open_refs_tab(item_id))

    def _open_refs_tab(self, item_id):
        key = ("refs", item_id)
        if key in self.pdf_tabs:
            self.tabs.setCurrentWidget(self.pdf_tabs[key])
            return
        row = next((r for r in self.model.rows if r["id"] == item_id), None)
        name = f"{row['first_author']} {row['year']}".strip() if row else "paper"
        tab = self._refs_panel(item_id, name, compact=False)
        idx = self.tabs.addTab(tab, f"Refs · {name}")
        self.tabs.setCurrentIndex(idx)
        self.pdf_tabs[key] = tab

    def navigate_to(self, kind, ident):
        """Select a lab or collection in the sidebar."""
        def walk(node):
            for i in range(node.childCount()):
                ch = node.child(i)
                d = ch.data(0, Qt.UserRole) or {}
                if d.get("kind") == kind and d.get("id") == ident:
                    return ch
                hit = walk(ch)
                if hit:
                    return hit
            return None
        it = walk(self.tree.invisibleRootItem())
        if it:
            self.tabs.setCurrentIndex(0)
            self.tree.setCurrentItem(it)

    def jump_to(self, item_id, lab=None, collection=None):
        """Show a paper: in the current list if it is there, otherwise in All items."""
        self.tabs.setCurrentIndex(0)
        for i, r in enumerate(self.model.rows):
            if r["id"] == item_id:
                self.table.selectRow(i)
                self.table.scrollTo(self.model.index(i, 0))
                return
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.tag = None
        self.view, self.collection, self.lab = "all", collection, lab
        if lab is None and collection is None:
            self.list_title.setText("All items")
        self._update_context()
        self.load_tree()

        def done(rows):
            self._show_rows(rows, {item_id})
        self.loading = True
        run_bg(self.api.get, "/api/items", view="all", lab=lab, collection=collection, sort=self.sort,
               order=self.order, on_done=done, on_error=self._load_failed)

    def open_attachment(self, att):
        """Open a supplementary or other file with its usual program."""
        p = Path(att["path"])
        if p.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
            return

        def done(res):
            self.cache_dir.mkdir(exist_ok=True)
            dst = self.cache_dir / re.split(r"[\\/]", att["path"])[-1]
            dst.write_bytes(res[0])
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(dst)))
        run_bg(self.api.raw, f"/api/attachments/{att['id']}/file", on_done=done, on_error=self.error)

    def drop_to_group(self, ids, gid):
        name = next((g["name"] for g in self.groups if g["id"] == gid), "collection")
        self.bulk(ids, "add_collection", gid, after=lambda: self.flash(f"Added {len(ids)} to {name}"))

    def tag_selected(self, ids):
        tag, ok = QInputDialog.getText(self, "Add tag", "Tag:")
        if ok and tag.strip():
            self.bulk(ids, "add_tag", tag.strip())

    def delete_selected(self):
        ids = self.selected_ids()
        if not ids:
            return
        n = len(ids)
        if QMessageBox.question(self, "Delete", f"Delete {n} paper{'s' if n > 1 else ''}?\n"
                                "PDFs are moved to the library's trash folder.") != QMessageBox.Yes:
            return
        self.bulk(ids, "delete")

    def new_group(self, parent, add_ids=None):
        name, ok = QInputDialog.getText(self, "New subcollection" if parent else "New collection", "Name:")
        if not ok or not name.strip():
            return

        def done(r):
            if add_ids:
                self.bulk(add_ids, "add_collection", r["id"])
            else:
                self.load_tree()
        run_bg(self.api.post, "/api/collections", {"name": name.strip(), "parent_id": parent}, on_done=done,
               on_error=self.error)

    def rename_group(self, gid, old):
        name, ok = QInputDialog.getText(self, "Rename collection", "Name:", text=old)
        if ok and name.strip() and name.strip() != old:
            run_bg(self.api.patch, f"/api/collections/{gid}", {"name": name.strip()},
                   on_done=lambda _: (self.load_tree(), self.list_title.setText(name.strip()) if self.collection == gid else None),
                   on_error=self.error)

    def move_group(self, gid, parent):
        run_bg(self.api.patch, f"/api/collections/{gid}", {"parent_id": parent}, on_done=lambda _: self.load_tree(),
               on_error=self.error)

    def delete_group(self, gid, name):
        if QMessageBox.question(self, "Delete collection", f"Delete the collection “{name}” and its subcollections?\n"
                                "The papers stay in the library.") != QMessageBox.Yes:
            return

        def done(_):
            if self.collection == gid:
                self.collection = None
                self.view = "all"
                self.list_title.setText("All items")
            self.reload_all()
        run_bg(self.api.delete, f"/api/collections/{gid}", on_done=done, on_error=self.error)

    # ------------------------------------------------------------------ adding
    def add_pdfs(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files", "", "PDF files (*.pdf);;All files (*)")
        if paths:
            self.upload(paths)

    def upload(self, paths):
        self.flash(f"Adding {len(paths)} file{'s' if len(paths) > 1 else ''}…")
        run_bg(self.api.upload, "/api/upload", paths, on_done=lambda _: self.poll(), on_error=self.error)

    def add_ids(self):
        d = AddIdsDialog(self.api, self)
        d.exec()
        if d.added:
            self.reload_all()

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import library file", "",
            "Library files (*.rdf *.ris *.enw *.bib *.xml *.json);;All files (*)")
        if not path:
            return
        self.flash("Importing…", 60000)

        def done(s):
            self.flash(f"Imported: {s['created']} new, {s['merged']} merged, {s['files_linked']} PDFs linked"
                       + (f", {s['files_missing']} PDFs not found" if s['files_missing'] else ""), 15000)
            self.reload_all()
        run_bg(self.api.upload, "/api/import", [path], field="file", on_done=done, on_error=self.error)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile() and Path(u.toLocalFile()).is_file()]
        if paths:
            self.upload(paths)
            e.acceptProposedAction()

    # ------------------------------------------------------------------ export
    def export(self, fmt, scope="auto", group=None, name=None):
        params = {"format": fmt}
        ids = self.selected_ids()
        if scope == "selected" or (scope == "auto" and len(ids) > 1):
            params["ids"] = ",".join(map(str, ids))
            fname = "selected"
        elif scope == "group":
            params["collection"] = group
            fname = name or "collection"
        elif scope == "lab":
            params["ids"] = ",".join(map(str, group))
            fname = name or "lab"
        else:
            rows = self.model.rows
            if self.view == "all" and self.collection is None and not self.tag and not self.search.text().strip():
                fname = "library"
            else:
                params["ids"] = ",".join(str(r["id"]) for r in rows)
                fname = re.sub(r"[^\w\- ]", "", self.list_title.text()) or "export"
        path, _ = QFileDialog.getSaveFileName(self, "Export", f"{fname}.{EXT[fmt]}")
        if not path:
            return

        def done(res):
            Path(path).write_bytes(res[0])
            self.flash(f"Exported to {path}")
        run_bg(self.api.raw, "/api/export", **params, on_done=done, on_error=self.error)

    # ------------------------------------------------------------------ PDFs
    def _open_current(self):
        ids = self.selected_ids()
        if len(ids) == 1:
            self.open_pdf(ids[0])

    def _local_pdf(self, item_id):
        it = self.api.get(f"/api/items/{item_id}")
        atts = [a for a in it.get("attachments", []) if not a.get("missing")]
        if not atts:
            raise ApiError("This item has no PDF")
        p = Path(atts[0]["path"])
        if p.exists():
            return str(p), it
        # library is on another computer: fetch a copy
        self.cache_dir.mkdir(exist_ok=True)
        fname = re.split(r"[\\/]", atts[0]["path"])[-1]
        dst = self.cache_dir / f"{item_id}-{fname}"
        if not dst.exists():
            data, _ = self.api.raw(f"/api/items/{item_id}/pdf")
            dst.write_bytes(data)
        return str(dst), it

    def _refs_panel(self, item_id, name, compact):
        from .refstab import ReferencesTab
        tab = ReferencesTab(self.api, item_id, name, compact=compact)
        tab.selectItem.connect(lambda iid: self.jump_to(iid))
        tab.status.connect(self.flash)
        tab.changed.connect(self.reload_all)
        return tab

    def open_pdf(self, item_id, page=None, find="", show_refs=False, on_fail=None):
        if item_id in self.pdf_tabs:
            tab = self.pdf_tabs[item_id]
            self.tabs.setCurrentWidget(tab)
            if show_refs:
                tab.show_refs(True)
            if page:
                tab.goto(page, find)
            return

        def done(res):
            path, it = res
            label = f"{(it['authors'][0].get('family') or it['authors'][0].get('literal', '')) if it['authors'] else ''} {it.get('year', '')}".strip()
            refs = self._refs_panel(item_id, label, compact=True)
            tab = PdfTab(path, it.get("title", ""), refs=refs)
            if show_refs:
                tab.show_refs(True)
            idx = self.tabs.addTab(tab, label or "PDF")
            self.tabs.setTabToolTip(idx, it.get("title", ""))
            self.tabs.setCurrentIndex(idx)
            self.pdf_tabs[item_id] = tab
            if page:
                tab.goto(page, find)
        run_bg(self._local_pdf, item_id, on_done=done, on_error=on_fail or self.error)

    def close_tab(self, idx):
        w = self.tabs.widget(idx)
        if idx == 0:
            return
        for k, v in list(self.pdf_tabs.items()):
            if v is w:
                del self.pdf_tabs[k]
        if hasattr(w, "close_doc"):
            w.close_doc()
        self.tabs.removeTab(idx)
        w.deleteLater()

    def _show_in_folder(self, item_id):
        def done(it):
            atts = [a for a in it.get("attachments", []) if not a.get("missing") and Path(a["path"]).exists()]
            if atts:
                show_in_folder(atts[0]["path"])
            else:
                self.flash("No local file")
        run_bg(self.api.get, f"/api/items/{item_id}", on_done=done, on_error=self.error)

    # ------------------------------------------------------------------ not recognized
    def load_unrecognized(self):
        run_bg(self.api.get, "/api/unrecognized", on_done=self._fill_unrec, on_error=self.error)

    def _fill_unrec(self, rows):
        self.list_count.setText(str(len(rows)))
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(12, 6, 12, 12)
        v.setSpacing(0)
        if not rows:
            lab = QLabel("Nothing here")
            lab.setObjectName("emptyLabel")
            lab.setAlignment(Qt.AlignCenter)
            v.addStretch(1)
            v.addWidget(lab)
            v.addStretch(2)
        for r in rows:
            row = QWidget()
            row.setObjectName("unrecRow")
            outer = QVBoxLayout(row)
            outer.setContentsMargins(4, 8, 4, 8)
            outer.setSpacing(4)
            name = QLabel(r["name"])
            name.setObjectName("unrecName")
            name.setToolTip(r["path"])
            outer.addWidget(name)
            why = QLabel(r["reason"] + ("" if r["exists"] else " · file no longer exists"))
            why.setObjectName("metaLabel")
            outer.addWidget(why)
            h = QHBoxLayout()
            h.setSpacing(6)
            ob = QPushButton("Open")
            ob.clicked.connect(lambda _=False, rid=r["id"], p=r["path"]: self._open_unrec(rid, p))
            h.addWidget(ob)
            att = QPushButton("Attach to paper…")
            att.clicked.connect(lambda _=False, rid=r["id"], hint=r.get("item_hint"): self._unrec_attach(rid, hint))
            h.addWidget(att)
            doi = QLineEdit()
            doi.setPlaceholderText("DOI")
            doi.setFixedWidth(190)
            h.addWidget(doi)
            ad = QPushButton("Add by DOI")
            ad.clicked.connect(lambda _=False, rid=r["id"], e=doi: self._unrec_add(rid, e.text().strip()))
            doi.returnPressed.connect(ad.click)
            h.addWidget(ad)
            anyway = QPushButton("Add without lookup")
            anyway.clicked.connect(lambda _=False, rid=r["id"]: self._unrec_add(rid, ""))
            h.addWidget(anyway)
            h.addStretch(1)
            ig = QPushButton("Ignore")
            ig.clicked.connect(lambda _=False, rid=r["id"]: run_bg(self.api.post, f"/api/unrecognized/{rid}/ignore",
                                                                   on_done=lambda _: self.reload_all(), on_error=self.error))
            h.addWidget(ig)
            outer.addLayout(h)
            v.addWidget(row)
        v.addStretch(1)
        self.unrec_area.setWidget(w)
        self.stack.setCurrentWidget(self.unrec_area)
        self.detail.show_empty()

    def _open_unrec(self, rid, path):
        if Path(path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            return

        def done(res):
            self.cache_dir.mkdir(exist_ok=True)
            dst = self.cache_dir / f"unrec-{rid}.pdf"
            dst.write_bytes(res[0])
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(dst)))
        run_bg(self.api.raw, f"/api/unrecognized/{rid}/pdf", on_done=done, on_error=self.error)

    def _unrec_attach(self, rid, hint=None):
        from .dialogs import PaperPicker
        d = PaperPicker(self.api, self, preselect=hint)
        if not d.exec() or not d.item_id:
            return

        def done(r):
            self.flash("Attached" if r.get("status") != "missing" else "File no longer exists")
            self.reload_all()
        run_bg(self.api.post, f"/api/unrecognized/{rid}/attach", {"item_id": d.item_id, "role": d.role},
               on_done=done, on_error=self.error)

    def _unrec_add(self, rid, doi):
        def done(r):
            st = r.get("status")
            if st == "added":
                self.flash("Added to Inbox")
                self.reload_all()
            elif st in ("attached", "supplement"):
                self.flash("Attached to the paper with that DOI")
                self.reload_all()
            elif st == "doi_not_found":
                self.flash("DOI not found")
            else:
                self.flash("File no longer exists")
                self.reload_all()
        run_bg(self.api.post, f"/api/unrecognized/{rid}/add", {"doi": doi}, on_done=done, on_error=self.error)

    # ------------------------------------------------------------------ misc
    def settings(self):
        d = SettingsDialog(self.api, self.client_cfg, self.hosting, self)
        if d.exec():
            self.flash("Settings saved")

    def show_log(self):
        def done(rows):
            from PySide6.QtWidgets import QDialog, QPlainTextEdit, QDialogButtonBox
            dlg = QDialog(self)
            dlg.setWindowTitle("Activity log")
            dlg.resize(720, 480)
            v = QVBoxLayout(dlg)
            t = QPlainTextEdit()
            t.setReadOnly(True)
            t.setPlainText("\n".join(time.strftime("%Y-%m-%d %H:%M:%S  ", time.localtime(r["t"])) + r["msg"] for r in rows))
            v.addWidget(t)
            bb = QDialogButtonBox(QDialogButtonBox.Close)
            bb.rejected.connect(dlg.reject)
            v.addWidget(bb)
            dlg.exec()
        run_bg(self.api.get, "/api/log", limit=500, on_done=done, on_error=self.error)

    quit_requested = Signal()
    commandsArrived = Signal(list)

    def quit_app(self):
        self.quit_requested.emit()

    def closeEvent(self, e):
        if self.hosting:
            e.ignore()
            self.hide()
            self.hidden_to_tray()
        else:
            e.accept()
            self.quit_requested.emit()

    def hidden_to_tray(self):
        pass  # replaced by the app
