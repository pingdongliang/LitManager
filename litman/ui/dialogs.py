"""Dialogs: add by identifier, settings, help."""
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QPushButton, QTextBrowser, QVBoxLayout, QWidget, QGroupBox)

from .widgets import run_bg


class LibraryChoiceDialog(QDialog):
    """First run of the installed app: where the library lives."""

    def __init__(self, default, parent=None):
        super().__init__(parent)
        self.setWindowTitle("LitManager")
        self.setMinimumWidth(520)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Library folder"))
        row = QHBoxLayout()
        self.edit = QLineEdit(default)
        row.addWidget(self.edit, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        row.addWidget(browse)
        v.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.error = QLabel("")
        self.error.setObjectName("errorLabel")
        v.addWidget(self.error)

    def browse(self):
        p = QFileDialog.getExistingDirectory(self, "Library folder", self.edit.text())
        if p:
            self.edit.setText(os.path.normpath(p))

    def path(self) -> str:
        return os.path.normpath(self.edit.text().strip().strip('"'))

    def ok(self):
        p = self.path()
        if not p or not os.path.isabs(p):
            self.error.setText("Choose a folder.")
            return
        try:
            os.makedirs(p, exist_ok=True)
        except OSError as e:
            self.error.setText(str(e))
            return
        self.accept()


class AddIdsDialog(QDialog):
    def __init__(self, api, parent=None):
        super().__init__(parent)
        self.api = api
        self.added = 0
        self.setWindowTitle("Add by DOI or PMID")
        self.resize(560, 420)
        v = QVBoxLayout(self)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("10.1016/j.neuron.2016.01.018\nPMID 26875622")
        v.addWidget(self.text, 1)
        self.result = QListWidget()
        self.result.setVisible(False)
        v.addWidget(self.result, 1)
        bb = QDialogButtonBox()
        self.go = bb.addButton("Add", QDialogButtonBox.AcceptRole)
        bb.addButton(QDialogButtonBox.Close)
        bb.accepted.connect(self.run)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def run(self):
        txt = self.text.toPlainText().strip()
        if not txt:
            return
        self.go.setEnabled(False)
        self.go.setText("Looking up…")

        def done(res):
            self.go.setEnabled(True)
            self.go.setText("Add")
            self.result.setVisible(True)
            self.result.clear()
            for r in res or []:
                self.result.addItem(QListWidgetItem(f"{r['status']:<20}  {r['id']}  {r.get('title', '')[:90]}"))
            self.added += sum(1 for r in res or [] if r["status"] == "added")
            if not res:
                self.result.addItem("No DOI or PMID found in the text")

        def fail(m):
            self.go.setEnabled(True)
            self.go.setText("Add")
            self.result.setVisible(True)
            self.result.addItem(m)
        run_bg(self.api.post, "/api/add_ids", {"text": txt}, on_done=done, on_error=fail, timeout=600)


class PaperPicker(QDialog):
    """Choose the paper a file belongs to."""

    def __init__(self, api, parent=None, preselect=None):
        super().__init__(parent)
        self.api = api
        self.item_id = None
        self.role = ""
        self.setWindowTitle("Attach to paper")
        self.resize(640, 460)
        v = QVBoxLayout(self)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Search title, author, year")
        self.q.setClearButtonEnabled(True)
        v.addWidget(self.q)
        self.list = QListWidget()
        v.addWidget(self.list, 1)
        self.as_main = QCheckBox("Use as the main PDF")
        v.addWidget(self.as_main)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Attach")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.list.itemDoubleClicked.connect(lambda _: self._ok())
        from PySide6.QtCore import QTimer
        self.t = QTimer(self, singleShot=True, interval=250)
        self.t.timeout.connect(self.search)
        self.q.textChanged.connect(lambda _: self.t.start())
        self.preselect = preselect
        self.search()

    def search(self):
        run_bg(self.api.get, "/api/items", q=self.q.text().strip(), scope="basic", sort="added",
               on_done=self.fill)

    def fill(self, rows):
        self.list.clear()
        for r in rows[:300]:
            it = QListWidgetItem(f"{r['first_author']} {r['year']} — {r['title']}")
            it.setData(Qt.UserRole, r["id"])
            self.list.addItem(it)
            if r["id"] == self.preselect:
                self.list.setCurrentItem(it)

    def _ok(self):
        it = self.list.currentItem()
        if not it:
            return
        self.item_id = it.data(Qt.UserRole)
        self.role = "main" if self.as_main.isChecked() else ""
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, api, client_cfg, hosting, parent=None, **_):
        super().__init__(parent)
        self.api = api
        self.client_cfg = client_cfg
        self.hosting = hosting
        self.setWindowTitle("Settings")
        self.resize(620, 520)
        v = QVBoxLayout(self)

        g1 = QGroupBox("Watched folders")
        g1l = QVBoxLayout(g1)
        self.folders = QListWidget()
        g1l.addWidget(self.folders)
        hb = QHBoxLayout()
        addb = QPushButton("Add folder…")
        addb.clicked.connect(self.add_folder)
        typ = QPushButton("Add path…")
        typ.clicked.connect(self.add_path)
        rem = QPushButton("Remove")
        rem.clicked.connect(lambda: [self.folders.takeItem(self.folders.row(i)) for i in self.folders.selectedItems()])
        self.recursive = QCheckBox("Include subfolders")
        self.recursive.toggled.connect(self._toggle_rec)
        self.folders.currentItemChanged.connect(self._sel)
        hb.addWidget(addb)
        hb.addWidget(typ)
        hb.addWidget(rem)
        hb.addStretch(1)
        hb.addWidget(self.recursive)
        g1l.addLayout(hb)
        v.addWidget(g1)

        g2 = QGroupBox("Files")
        f2 = QFormLayout(g2)
        self.policy = QComboBox()
        self.policy.addItem("Copy into library", "copy")
        self.policy.addItem("Move into library", "move")
        self.policy.addItem("Leave where they are", "leave")
        f2.addRow("PDFs from watched folders", self.policy)
        self.rename = QCheckBox("Rename to “Year - Authors - Title”")
        f2.addRow("", self.rename)
        self.lib = QLabel("")
        self.lib.setTextInteractionFlags(Qt.TextSelectableByMouse)
        f2.addRow("Library folder", self.lib)
        v.addWidget(g2)

        g3 = QGroupBox("Online lookup")
        f3 = QFormLayout(g3)
        self.email = QLineEdit()
        self.email.setPlaceholderText("you@example.edu")
        f3.addRow("Contact email", self.email)
        self.proxy = QLineEdit()
        self.proxy.setPlaceholderText("https://…/login?url=")
        f3.addRow("Library proxy link", self.proxy)
        v.addWidget(g3)

        g4 = QGroupBox("This computer")
        f4 = QFormLayout(g4)
        self.server = QLineEdit(client_cfg.get("server_url", ""))
        self.server.setPlaceholderText("Empty = this computer holds the library")
        f4.addRow("Library server", self.server)
        self.autostart = QCheckBox("Start LitManager when I sign in")
        if sys.platform == "win32":
            self.autostart.setChecked(autostart_enabled())
            f4.addRow("", self.autostart)
        v.addWidget(g4)

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.error = QLabel("")
        self.error.setObjectName("errorLabel")
        v.addWidget(self.error)
        run_bg(api.get, "/api/settings", on_done=self.fill, on_error=lambda m: self.error.setText(m))
        run_bg(api.get, "/api/status", on_done=lambda s: self.lib.setText(s.get("library_dir", "")))

    def fill(self, s):
        for w in s.get("watched_folders", []):
            self._add_item(w["path"], w.get("recursive", False))
        self.policy.setCurrentIndex(max(0, self.policy.findData(s.get("outside_files", "copy"))))
        self.rename.setChecked(bool(s.get("rename_files", True)))
        self.email.setText(s.get("contact_email", ""))
        self.proxy.setText(s.get("proxy_prefix", ""))

    def _add_item(self, path, rec):
        it = QListWidgetItem(path + ("   (with subfolders)" if rec else ""))
        it.setData(Qt.UserRole, {"path": path, "recursive": rec})
        self.folders.addItem(it)

    def _sel(self, cur, _prev):
        if cur:
            self.recursive.blockSignals(True)
            self.recursive.setChecked(cur.data(Qt.UserRole)["recursive"])
            self.recursive.blockSignals(False)

    def _toggle_rec(self, on):
        it = self.folders.currentItem()
        if it:
            d = it.data(Qt.UserRole)
            d["recursive"] = on
            it.setData(Qt.UserRole, d)
            it.setText(d["path"] + ("   (with subfolders)" if on else ""))

    def add_folder(self):
        # On the library computer folders are picked here; from another computer type the path instead.
        p = QFileDialog.getExistingDirectory(self, "Watch folder")
        if p:
            self._add_item(os.path.normpath(p), False)

    def add_path(self):
        from PySide6.QtWidgets import QInputDialog
        p, ok = QInputDialog.getText(self, "Add path", "Folder path on the library computer:")
        if ok and p.strip():
            self._add_item(p.strip().strip('"'), False)

    def save(self):
        folders = [self.folders.item(i).data(Qt.UserRole) for i in range(self.folders.count())]
        body = {"watched_folders": folders, "outside_files": self.policy.currentData(),
                "rename_files": self.rename.isChecked(), "contact_email": self.email.text().strip(),
                "proxy_prefix": self.proxy.text().strip()}

        def done(r):
            if r.get("errors"):
                self.error.setText("\n".join(r["errors"]))
                return
            self.client_cfg["server_url"] = self.server.text().strip()
            from .. import config
            cfg = config.load_config()
            cfg["server_url"] = self.client_cfg["server_url"]
            config.save_config(cfg)
            if sys.platform == "win32":
                set_autostart(self.autostart.isChecked())
            self.accept()
        run_bg(self.api.put, "/api/settings", body, on_done=done, on_error=lambda m: self.error.setText(m))


def startup_link() -> Path:
    return Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup\LitManager.bat"


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_enabled() -> bool:
    from .. import config
    if config.FROZEN:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, "LitManager")
            return True
        except OSError:
            return False
    return startup_link().exists()


def set_autostart(on: bool):
    from .. import config
    if config.FROZEN:     # installed app: registry Run entry, removed again by the uninstaller
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if on:
                winreg.SetValueEx(k, "LitManager", 0, winreg.REG_SZ, f'"{sys.executable}" --tray')
            else:
                try:
                    winreg.DeleteValue(k, "LitManager")
                except OSError:
                    pass
        return
    link = startup_link()
    if on:
        launcher = config.APP_DIR / "Start LitManager.bat"
        link.write_text(f'@echo off\r\ncall "{launcher}" --tray\r\n', encoding="utf-8")
    elif link.exists():
        link.unlink()


HELP = """
<h3>Adding papers</h3>
<ul>
<li>Drop PDFs on the window, or use <b>Add ▸ PDF files</b>.</li>
<li>Any PDF saved into the library's <code>Inbox</code> folder, the library folder itself, or a watched folder is picked up within a few seconds.</li>
<li>Supplementary files can go in the <code>Inbox</code> too (see below).</li>
<li>Each PDF is identified from the DOI printed in it, its title, or a file name like <code>2016 - Gu et al. - Title.pdf</code>. It is then completed from Crossref, PubMed and OpenAlex.</li>
<li>New papers appear in <b>Inbox</b> until you put them in a group or mark them reviewed.</li>
<li>PDFs that are not papers (invoices, manuals…) go to <b>Not recognized</b>. Give them a DOI, add them anyway, or ignore them.</li>
<li>The same paper added twice is detected (DOI, PubMed ID, title or identical file) and not duplicated.</li>
</ul>
<h3>Collections and tags</h3>
<ul>
<li>Drag papers onto a collection in the left panel. Drag a collection onto another to nest it.</li>
<li>Right-click a collection to rename, delete, add a subcollection, export it or open its citation map.</li>
<li><b>View ▸ Show automatic tags</b> shows MeSH terms and other automatic tags.</li>
</ul>
<h3>Labs</h3>
<ul>
<li>Labs are found from authorship: a paper belongs to the lab of its last or corresponding author (the PI). Author identities come from OpenAlex, so people with the same name are kept apart.</li>
<li>Labs with one paper are not listed; <b>View ▸ Show all labs</b> lists them too. Right-click a lab to rename, merge (for example when a PI changed institutions), pin, hide or export it.</li>
<li>Drag papers onto a lab to add them by hand. <b>Remove from this lab</b> keeps them out even when authorship says otherwise.</li>
<li><b>Cites</b> and <b>Cited by</b> count citations inside the lab or collection you are looking at, or inside your whole library under All items.</li>
<li><b>Citation map</b> shows the papers on a timeline with an arrow for each citation, and lists papers that are cited but missing from your library — for a lab, the lab's own papers; for a collection, papers cited by two or more of its papers.</li>
</ul>
<h3>Supplementary files</h3>
<ul>
<li>Copy supplementary files (PDF, Excel, Word, video, zip…) into the <code>Inbox</code> together with the paper or later. They are matched to their paper by the DOI inside them, by publisher file names (<code>mmc1</code>, <code>MOESM</code>…) or by arriving with the paper, and stored in <code>Supplementary</code>.</li>
<li>Files that cannot be matched wait a few minutes, then appear under <b>Not recognized</b> with <b>Attach to paper</b>.</li>
<li>In the details, <b>Files</b> lists the main PDF and the supplements. Drop files there to attach them.</li>
</ul>
<h3>Search</h3>
<ul>
<li><b>Everything</b> searches titles, authors, journals, abstracts, notes, tags and the full text of every PDF. Matching text is shown above the details.</li>
<li>Words are matched by their start: <code>microgli</code> finds microglia and microglial. Use quotes for an exact phrase.</li>
</ul>
<h3>Library status</h3>
<ul>
<li><b>Not checked</b>: not yet matched with an online record (no internet, or no match). <b>Check online</b> retries.</li>
<li><b>No PDF</b>: references without a file. Use <b>Attach PDF</b> in the details.</li>
</ul>
<h3>Methods</h3>
<ul>
<li>Choose <b>Methods</b> next to the search box (or View ▸ Methods, Ctrl+M) to search only the Methods sections of your papers.</li>
<li>Type a method name (“western blot”, “TZM-bl”) or describe what you need (“how glutamate uptake was measured in astrocytes”). Each result shows the paper, its lab, the method heading, the text and the page; double-click opens the PDF there.</li>
<li>With the box empty, the tab lists the method headings found across your library; double-click a heading to see every paper that has it. The Lab box narrows to one lab.</li>
</ul>
<h3>References of a paper</h3>
<ul>
<li><b>References</b> in a paper's details (or right-click ▸ References) lists every paper it cites, with DOI and whether it is in your library or has a free PDF.</li>
<li>Double-click a reference: one in your library is shown there; any other opens its publisher page. <b>Download PDF</b> (right-click) fetches a free copy and adds it to the library; <b>Download free PDFs</b> gets them all.</li>
<li>Reference lists come from OpenAlex; when it has none, from the list the publisher gave Crossref; failing that, <b>Read from PDF</b> reads it from the paper itself. Details are fetched once in the background and kept, so the list opens straight away.</li>
<li>Paywalled papers open through your library's proxy when <b>Settings ▸ Library proxy link</b> is filled in (ask the library for its "proxy prefix" or "EZproxy link").</li>
</ul>
<h3>Word</h3>
<ul>
<li>The <b>LitManager</b> tab in Word inserts citations from this library. LitManager must be running; Word starts it in the tray if it is not.</li>
<li><b>Insert Citation</b> opens the panel: search, press Enter or double-click to add papers to the citation, set pages if needed, then <b>Insert</b>. Several papers can go in one citation.</li>
<li><b>Suggest</b> finds references for the selected sentence (or the sentence with the cursor): first papers in your library, then everything PubMed and OpenAlex return. Online hits you already own are marked “in your library” and can be cited straight away. Double-click one, or select several and press <b>Cite</b>; the citation goes at the end of the sentence and joins any citation already there. Outside papers are added to your library first, with their free PDF when there is one. Only a few key terms are sent online, never your sentence.</li>
<li>Each suggestion shows the one sentence in that paper that supports yours, with its section and page. Right-click ▸ <b>Show the passage in the PDF</b> opens the paper here at that page with the sentence found.</li>
<li>Papers are kept only when a passage really supports your sentence, not merely shares its topic, so a few good matches are shown instead of everything on the subject. <b>Show weaker matches</b> lists the rest. Specific terms in your sentence (genes, proteins, cell lines, drugs) must appear in the paper, and matches in Results and the Abstract count for more than ones in the Introduction.</li>
<li>When the supporting sentence itself cites other work, those works are listed under it (↳ “cited for this”) and the suggestion is marked “background statement”: for a fact a paper only repeats, the works it cites are usually the accurate reference. Double-click one to cite it; papers you do not have are added first.</li>
<li>A short phrase with no verb (“HIV genome and protein functions”) is matched as a topic: more results, reviews welcome. A full sentence is checked as a claim.</li>
<li><b>Best match</b> ranks by support. <b>Original</b> puts the earliest paper that the other matches cite first, marked “original”. <b>Latest</b> puts the newest first and limits the online search to the last 5 years. The <b>Lab</b> box narrows to one lab's papers, and <b>No reviews</b> keeps primary research only. Papers already cited in the document are marked.</li>
<li>Matching runs on this computer with two small language models, downloaded once the first time LitManager starts after this update (about 130 MB and 90 MB). Until then suggestions use keywords only.</li>
<li><b>Edit Citation</b> loads the citation at the cursor into the panel. <b>Bibliography</b> inserts the reference list at the cursor; it updates with every change.</li>
<li><b>Style</b> switches the whole document to another journal's format. <b>More Styles</b> finds any of about 10,000 journal styles.</li>
<li><b>Convert Zotero / EndNote</b> turns citations made with Zotero, Mendeley or EndNote into LitManager citations; papers you do not have yet go to the Inbox.</li>
<li><b>Save Copy for Zotero</b> writes a copy that Zotero users can keep editing. <b>Remove Field Codes</b> turns citations into plain text for the final submission — keep a copy with live citations.</li>
<li>Citations carry their reference data inside the document, so it still formats on a computer without your library.</li>
</ul>
<h3>Importing and exporting</h3>
<ul>
<li>Import Zotero RDF, RIS (EndNote, Mendeley and most other tools), BibTeX, EndNote XML or CSL-JSON. PDFs referenced by the file are found by name in the library folder.</li>
<li>Export the current list, a group (right-click it) or the selected papers.</li>
</ul>
<h3>Files</h3>
<ul>
<li>Main PDFs live in the library folder, supplements in its <code>Supplementary</code> subfolder. The database is in the hidden <code>.litman</code> subfolder.</li>
<li>Deleting a paper moves its PDF to <code>.litman\\trash</code>.</li>
<li>Closing the window keeps LitManager running in the system tray so folders keep being watched. Quit from the tray icon.</li>
</ul>
"""


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Help")
        self.resize(620, 640)
        v = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setHtml(HELP)
        tb.setOpenExternalLinks(True)
        v.addWidget(tb)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
