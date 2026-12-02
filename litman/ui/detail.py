"""Right-hand panel: one item's details, editable in place."""
import html
import re
import time

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget, QFileDialog, QMessageBox, QSizePolicy, QToolButton)

from .widgets import AutoHeightEdit, Chip, FlowLayout, FocusOutEdit, run_bg, hline

ITEM_TYPES = [("journalArticle", "Journal article"), ("preprint", "Preprint"), ("book", "Book"),
              ("bookSection", "Book chapter"), ("thesis", "Thesis"), ("report", "Report"),
              ("conferencePaper", "Conference paper"), ("webpage", "Web page"), ("document", "Document"),
              ("manuscript", "Manuscript")]

FIELDS = [("journal", "Journal"), ("journal_abbr", "Abbrev."), ("date", "Date"), ("volume", "Volume"),
          ("issue", "Issue"), ("pages", "Pages"), ("doi", "DOI"), ("pmid", "PMID"), ("pmcid", "PMCID"),
          ("url", "URL"), ("publisher", "Publisher"), ("issn", "ISSN")]


def authors_to_text(authors):
    lines = []
    for a in authors or []:
        if a.get("literal"):
            lines.append(a["literal"])
        else:
            lines.append(f"{a.get('family', '')}, {a.get('given', '')}".strip(", "))
    return "\n".join(lines)


def text_to_authors(text):
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if "," in line:
            fam, giv = line.split(",", 1)
            out.append({"family": fam.strip(), "given": giv.strip()})
        else:
            out.append({"literal": line})
    return out


class DetailPanel(QScrollArea):
    itemChanged = Signal(int)          # fields, tags, groups edited
    openPdf = Signal(int)
    deleted = Signal(int)
    status = Signal(str)
    jumpTo = Signal(int)
    openFile = Signal(dict)
    navigate = Signal(str, int)        # "lab" | "group", id
    openRefs = Signal(int)

    def __init__(self, api, parent=None):
        super().__init__(parent)
        self.api = api
        self.item = None
        self.groups = []
        self.all_labs = []
        self.ctx = (None, None, "")
        self.snippet = ""
        self.setAcceptDrops(True)
        self.setWidgetResizable(True)
        self.setObjectName("detail")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.show_empty()

    # ------------------------------------------------------------ building
    def show_empty(self, text="No item selected"):
        self.item = None
        w = QWidget()
        lay = QVBoxLayout(w)
        lab = QLabel(text)
        lab.setObjectName("emptyLabel")
        lab.setAlignment(Qt.AlignCenter)
        lay.addStretch(1)
        lay.addWidget(lab)
        lay.addStretch(2)
        self.setWidget(w)

    def show_multi(self, n):
        self.show_empty(f"{n} items selected")

    def load(self, item_id, snippet=""):
        self.snippet = snippet
        run_bg(self.api.get, f"/api/items/{item_id}", on_done=self.render,
               on_error=lambda m: self.show_empty(m))

    def set_groups(self, groups):
        self.groups = groups

    def set_labs(self, labs):
        self.all_labs = labs

    def set_context(self, lab, collection, name):
        changed = self.ctx[:2] != (lab, collection)
        self.ctx = (lab, collection, name)
        if changed and self.item:
            self._load_relations()

    def render(self, it):
        self.item = it
        root = QWidget()
        root.setObjectName("detailRoot")
        v = QVBoxLayout(root)
        v.setContentsMargins(16, 14, 16, 30)
        v.setSpacing(6)

        # badges
        top = QHBoxLayout()
        top.setSpacing(6)
        typ = QComboBox()
        typ.setObjectName("typeCombo")
        for key, label in ITEM_TYPES:
            typ.addItem(label, key)
        idx = typ.findData(it["item_type"])
        if idx < 0:
            typ.addItem(it["item_type"], it["item_type"])
            idx = typ.count() - 1
        typ.setCurrentIndex(idx)
        typ.currentIndexChanged.connect(lambda _: self.save({"item_type": typ.currentData()}))
        top.addWidget(typ)
        if it.get("inbox"):
            top.addWidget(self._badge("New", "new"))
        v_state = it.get("verified", 0)
        if v_state == 1:
            b = self._badge("Checked", "ok")
            b.setToolTip(it.get("verify_note", ""))
        elif v_state == -1:
            b = self._badge("Not found online", "warn")
        elif v_state == -2:
            b = self._badge("Lookup failed", "warn")
            b.setToolTip(it.get("verify_note", ""))
        else:
            b = self._badge("Not checked", "")
        top.addWidget(b)
        top.addStretch(1)
        v.addLayout(top)

        title = AutoHeightEdit(min_lines=1)
        title.setObjectName("titleEdit")
        title.setText(it.get("title", ""))
        title.setPlaceholderText("Title")
        title.editingFinished.connect(lambda: self.save({"title": " ".join(title.toPlainText().split())}))
        v.addWidget(title)

        if self.snippet:
            sn = QLabel(self._snippet_html(self.snippet))
            sn.setObjectName("snippet")
            sn.setWordWrap(True)
            sn.setTextFormat(Qt.RichText)
            v.addWidget(sn)

        # buttons
        btns = QHBoxLayout()
        btns.setSpacing(6)
        has_pdf = any(not a.get("missing") for a in it.get("attachments", []))
        b_open = QPushButton("Open PDF")
        b_open.setEnabled(has_pdf)
        b_open.clicked.connect(lambda: self.openPdf.emit(it["id"]))
        btns.addWidget(b_open)
        b_refs = QPushButton("References")
        b_refs.clicked.connect(lambda: self.openRefs.emit(it["id"]))
        btns.addWidget(b_refs)
        b_check = QPushButton("Check online")
        b_check.clicked.connect(self.check_online)
        btns.addWidget(b_check)
        if it.get("inbox"):
            b_rev = QPushButton("Mark reviewed")
            b_rev.clicked.connect(lambda: self.save({"inbox": 0}))
            btns.addWidget(b_rev)
        btns.addStretch(1)
        v.addLayout(btns)

        # authors
        v.addWidget(self._section("Authors"))
        auth = AutoHeightEdit(min_lines=2)
        auth.setObjectName("fieldEdit")
        auth.setPlaceholderText("Family, Given — one per line")
        auth.setText(authors_to_text(it.get("authors")))
        auth.editingFinished.connect(lambda: self.save({"authors": text_to_authors(auth.toPlainText())}))
        v.addWidget(auth)

        # fields
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(1)
        for key, label in FIELDS:
            le = QLineEdit(it.get(key) or "")
            le.setObjectName("fieldLine")
            le.setCursorPosition(0)
            le.editingFinished.connect(lambda k=key, w=le: self._field_done(k, w))
            row = le
            link = self._link_for(key, it.get(key))
            if link:
                row = QWidget()
                h = QHBoxLayout(row)
                h.setContentsMargins(0, 0, 0, 0)
                h.setSpacing(2)
                h.addWidget(le, 1)
                tb = QToolButton()
                tb.setText("↗")
                tb.setToolTip(link)
                tb.setObjectName("linkBtn")
                tb.setCursor(Qt.PointingHandCursor)
                tb.clicked.connect(lambda _=False, u=link: QDesktopServices.openUrl(QUrl(u)))
                h.addWidget(tb)
            lab = QLabel(label)
            lab.setObjectName("fieldLabel")
            form.addRow(lab, row)
        v.addLayout(form)

        # collections
        v.addWidget(self._section("Collections"))
        gw = QWidget()
        gl = FlowLayout(gw)
        names = {g["id"]: g for g in self.groups}
        for cid in it.get("collections", []):
            if cid in names:
                ch = Chip(self._group_path(cid, names))
                ch.removed.connect(lambda c=cid: self.bulk("remove_collection", c))
                gl.addWidget(ch)
        add_g = QComboBox()
        add_g.setObjectName("addCombo")
        add_g.addItem("+ Add to collection", None)
        for g in sorted(self.groups, key=lambda g: self._group_path(g["id"], names).lower()):
            if g["id"] not in it.get("collections", []):
                add_g.addItem(self._group_path(g["id"], names), g["id"])
        add_g.activated.connect(lambda i: add_g.itemData(i) and self.bulk("add_collection", add_g.itemData(i)))
        gl.addWidget(add_g)
        v.addWidget(gw)

        # labs
        v.addWidget(self._section("Labs"))
        lw = QWidget()
        ll = FlowLayout(lw)
        mine = {l["id"] for l in it.get("labs", [])}
        for lab in it.get("labs", []):
            ch = Chip(lab["name"])
            ch.setToolTip(lab.get("institution") or "")
            ch.setCursor(Qt.PointingHandCursor)
            ch.clicked.connect(lambda lid=lab["id"]: self.navigate.emit("lab", lid))
            ch.removed.connect(lambda lid=lab["id"]: self.bulk("remove_lab", lid))
            ll.addWidget(ch)
        add_l = QComboBox()
        add_l.setObjectName("addCombo")
        add_l.addItem("+ Add to lab", None)
        for lab in sorted(self.all_labs, key=lambda l: l["name"].lower()):
            if lab["id"] not in mine:
                add_l.addItem(lab["name"], lab["id"])
        add_l.activated.connect(lambda i: add_l.itemData(i) and self.bulk("add_lab", add_l.itemData(i)))
        ll.addWidget(add_l)
        v.addWidget(lw)

        # citations within the current lab / collection / library
        self.rel_box = QWidget()
        self.rel_layout = QVBoxLayout(self.rel_box)
        self.rel_layout.setContentsMargins(0, 0, 0, 0)
        self.rel_layout.setSpacing(2)
        v.addWidget(self.rel_box)

        # tags
        v.addWidget(self._section("Tags"))
        tw = QWidget()
        tl = FlowLayout(tw)
        for t in it.get("tags", []):
            if t.get("auto"):
                continue
            ch = Chip(t["tag"])
            ch.removed.connect(lambda tag=t["tag"]: self.bulk("remove_tag", tag))
            tl.addWidget(ch)
        tag_in = QLineEdit()
        tag_in.setObjectName("tagInput")
        tag_in.setPlaceholderText("+ Tag")
        tag_in.setFixedWidth(110)
        tag_in.returnPressed.connect(lambda: tag_in.text().strip() and self.bulk("add_tag", tag_in.text().strip()))
        tl.addWidget(tag_in)
        v.addWidget(tw)
        autos = [t["tag"] for t in it.get("tags", []) if t.get("auto")]
        if autos:
            al = QLabel("MeSH / automatic: " + "; ".join(autos))
            al.setObjectName("autoTags")
            al.setWordWrap(True)
            v.addWidget(al)

        # abstract
        v.addWidget(self._section("Abstract"))
        ab = FocusOutEdit()
        ab.setObjectName("abstractEdit")
        ab.setText(it.get("abstract", ""))
        ab.setMinimumHeight(170)
        ab.editingFinished.connect(lambda: self.save({"abstract": ab.toPlainText().strip()}))
        v.addWidget(ab)

        # notes
        head = QHBoxLayout()
        head.addWidget(self._section("Notes"))
        head.addStretch(1)
        add_n = QPushButton("Add note")
        add_n.setObjectName("smallBtn")
        add_n.clicked.connect(self.add_note)
        head.addWidget(add_n)
        v.addLayout(head)
        for n in it.get("notes", []):
            v.addWidget(self._note_widget(n))

        # files: main PDF and supplements
        v.addWidget(self._section("Files"))
        n_supp = 0
        for a in it.get("attachments", []):
            if a.get("role") == "supp":
                n_supp += 1
            v.addWidget(self._att_widget(a, n_supp))
        attach_b = QPushButton("Attach file…")
        attach_b.setObjectName("smallBtn")
        attach_b.clicked.connect(self.attach_pdf)
        hb = QHBoxLayout()
        hb.addWidget(attach_b)
        hb.addStretch(1)
        v.addLayout(hb)

        meta = QLabel(f"Added {time.strftime('%Y-%m-%d %H:%M', time.localtime(it['date_added'] or 0))}"
                      + (f" · from {html.escape(it['source'])}" if it.get("source") else ""))
        meta.setObjectName("metaLabel")
        v.addSpacing(10)
        v.addWidget(meta)
        v.addStretch(1)
        self.setWidget(root)
        self._load_relations()

    # ------------------------------------------------------------ pieces
    def _badge(self, text, kind):
        l = QLabel(text)
        l.setObjectName("badge")
        l.setProperty("kind", kind)
        return l

    def _section(self, text):
        l = QLabel(text.upper())
        l.setObjectName("sectionLabel")
        return l

    def _snippet_html(self, s):
        s = html.escape(s).replace("[[", "<b style='background:#fde68a;color:#1d1f1e'>").replace("]]", "</b>")
        return "<span>" + " ".join(s.split()) + "</span>"

    def _group_path(self, cid, names):
        parts, node, guard = [], names.get(cid), 0
        while node and guard < 20:
            parts.append(node["name"])
            node = names.get(node.get("parent_id"))
            guard += 1
        return " / ".join(reversed(parts))

    def _link_for(self, key, val):
        if not val:
            return ""
        if key == "doi":
            return "https://doi.org/" + val
        if key == "pmid":
            return f"https://pubmed.ncbi.nlm.nih.gov/{val}/"
        if key == "pmcid":
            return f"https://pmc.ncbi.nlm.nih.gov/articles/{val}/"
        if key == "url" and re.match(r"https?://", val):
            return val
        return ""

    def _note_widget(self, n):
        w = QWidget()
        w.setObjectName("noteBox")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        ed = AutoHeightEdit(min_lines=3)
        ed.setObjectName("noteEdit")
        ed.setText(n.get("text", ""))
        ed.editingFinished.connect(lambda: run_bg(self.api.patch, f"/api/notes/{n['id']}", {"text": ed.toPlainText()},
                                                  on_error=self.status.emit))
        lay.addWidget(ed)
        bar = QHBoxLayout()
        bar.setContentsMargins(8, 0, 4, 2)
        when = QLabel(time.strftime("%Y-%m-%d", time.localtime(n.get("modified") or n.get("created") or 0)))
        when.setObjectName("metaLabel")
        bar.addWidget(when)
        bar.addStretch(1)
        dl = QToolButton()
        dl.setText("Delete")
        dl.setObjectName("noteDel")
        dl.clicked.connect(lambda: self._delete_note(n["id"]))
        bar.addWidget(dl)
        lay.addLayout(bar)
        return w

    def _att_widget(self, a, n_supp=0):
        from pathlib import Path
        w = QWidget()
        w.setObjectName("attBox")
        w.setProperty("missing", bool(a.get("missing")))
        h = QHBoxLayout(w)
        h.setContentsMargins(8, 4, 6, 4)
        h.setSpacing(4)
        is_main = a.get("role") != "supp"
        kind = QLabel("PDF" if is_main else f"Supp {n_supp}")
        kind.setObjectName("attKind")
        kind.setProperty("main", is_main)
        h.addWidget(kind)
        name = re.split(r"[\\/]", a["path"])[-1]
        lab = QLabel(name if not a.get("missing") else f"{name}  (file not found)")
        lab.setToolTip(a["path"])
        lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        h.addWidget(lab, 1)
        if not a.get("missing"):
            o = QToolButton()
            o.setText("Open")
            if is_main and name.lower().endswith(".pdf"):
                o.clicked.connect(lambda: self.openPdf.emit(self.item["id"]))
            else:
                o.clicked.connect(lambda: self.openFile.emit(a))
            h.addWidget(o)
            if Path(a["path"]).exists():
                f = QToolButton()
                f.setText("Folder")
                f.setToolTip("Show in folder")
                f.clicked.connect(lambda: show_in_folder(a["path"]))
                h.addWidget(f)
        more = QToolButton()
        more.setText("⋯")
        more.setPopupMode(QToolButton.InstantPopup)
        from PySide6.QtWidgets import QMenu
        m = QMenu(more)
        if not is_main and name.lower().endswith(".pdf") and not a.get("missing"):
            m.addAction("Make main PDF", lambda: self._att_action(a["id"], "main"))
        m.addAction("Remove file…", lambda: self._att_action(a["id"], "remove", name))
        more.setMenu(m)
        h.addWidget(more)
        return w

    def _att_action(self, att_id, what, name=""):
        iid = self.item["id"]
        if what == "main":
            run_bg(self.api.patch, f"/api/attachments/{att_id}", {"role": "main"},
                   on_done=lambda _: (self.load(iid, self.snippet), self.itemChanged.emit(iid)), on_error=self.status.emit)
        elif what == "remove":
            if QMessageBox.question(self, "Remove file", f"Remove “{name}” from this paper?\n"
                                    "The file is moved to the library's trash folder.") != QMessageBox.Yes:
                return
            run_bg(self.api.delete, f"/api/attachments/{att_id}",
                   on_done=lambda _: (self.load(iid, self.snippet), self.itemChanged.emit(iid)), on_error=self.status.emit)

    # ------------------------------------------------------------ citations in context
    def _load_relations(self):
        if not self.item or not hasattr(self, "rel_box"):
            return
        iid = self.item["id"]
        lab, coll, _name = self.ctx
        run_bg(self.api.get, f"/api/items/{iid}/relations", lab=lab, collection=coll,
               on_done=lambda r: self._show_relations(iid, r), on_error=lambda m: None)

    def _show_relations(self, iid, rel):
        if not self.item or self.item["id"] != iid:
            return
        try:
            lay = self.rel_layout
        except RuntimeError:
            return
        while lay.count():
            w = lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        where = self.ctx[2] or "your library"
        for key, label in (("cites", "Cites"), ("cited_by", "Cited by")):
            rows = rel.get(key, [])
            if not rows:
                continue
            lay.addWidget(self._section(f"{label} ({len(rows)}) · {where}"))
            for r in rows[:40]:
                clean = re.sub(r"<[^>]+>", "", r["title"] or "")
                b = QPushButton(f"{r['first_author']} {r['year']} — {clean}")
                b.setObjectName("relLink")
                b.setToolTip(r["title"])
                b.setCursor(Qt.PointingHandCursor)
                b.setFlat(True)
                b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                b.clicked.connect(lambda _=False, i=r["id"]: self.jumpTo.emit(i))
                lay.addWidget(b)
        if not rel.get("cites") and not rel.get("cited_by"):
            l = QLabel(f"No citation links in {where}")
            l.setObjectName("metaLabel")
            lay.addWidget(self._section("Citations"))
            lay.addWidget(l)

    # ------------------------------------------------------------ dropping files
    def dragEnterEvent(self, e):
        if self.item and e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if self.item and e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        if not self.item:
            return
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        e.acceptProposedAction()
        self._upload_files(paths)

    def _upload_files(self, paths):
        iid = self.item["id"]
        if not paths:
            return
        self.status.emit(f"Attaching {len(paths)} file{'s' if len(paths) > 1 else ''}…")

        def one(rest):
            if not rest:
                self.load(iid, self.snippet)
                self.itemChanged.emit(iid)
                return
            run_bg(self.api.upload, f"/api/items/{iid}/attach", [rest[0]], field="file",
                   on_done=lambda _: one(rest[1:]), on_error=self.status.emit)
        one(list(paths))

    # ------------------------------------------------------------ actions
    def _field_done(self, key, w):
        val = w.text().strip()
        if (self.item.get(key) or "") != val:
            data = {key: val}
            if key == "date":
                m = re.search(r"(1[6-9]\d\d|20\d\d)", val)
                data["year"] = m.group(1) if m else ""
            self.save(data, rerender=key in ("doi", "pmid", "pmcid", "url"))

    def save(self, data, rerender=True):
        if not self.item:
            return
        iid = self.item["id"]

        def done(it):
            self.item = it
            self.itemChanged.emit(iid)
            if rerender:
                self.render(it)
        run_bg(self.api.patch, f"/api/items/{iid}", data, on_done=done, on_error=self.status.emit)

    def bulk(self, action, value):
        iid = self.item["id"]
        run_bg(self.api.post, "/api/items/bulk", {"ids": [iid], "action": action, "value": value},
               on_done=lambda _: (self.itemChanged.emit(iid), self.load(iid, self.snippet)),
               on_error=self.status.emit)

    def check_online(self):
        iid = self.item["id"]
        self.status.emit("Looking up online…")

        def done(r):
            f = r.get("filled", [])
            self.status.emit("Updated: " + ", ".join(f) if f else "Checked — nothing missing")
            self.render(r["item"])
            self.itemChanged.emit(iid)
        run_bg(self.api.post, f"/api/items/{iid}/refresh", on_done=done, on_error=self.status.emit)

    def add_note(self):
        iid = self.item["id"]
        run_bg(self.api.post, f"/api/items/{iid}/notes", {"text": ""},
               on_done=lambda _: self.load(iid, self.snippet), on_error=self.status.emit)

    def _delete_note(self, nid):
        iid = self.item["id"]
        run_bg(self.api.delete, f"/api/notes/{nid}", on_done=lambda _: self.load(iid, self.snippet),
               on_error=self.status.emit)

    def attach_pdf(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Attach files", "", "All files (*)")
        if paths:
            self._upload_files(paths)


def show_in_folder(path):
    import os
    import subprocess
    import sys
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))
