"""Light touch styling on top of the native Windows/macOS style (follows light/dark mode)."""
STYLE = """
QLabel#listTitle { font-size: 11pt; font-weight: 600; }
QLabel#metaLabel, QLabel#activity { color: palette(placeholder-text); }
QLabel#emptyLabel { color: palette(placeholder-text); font-size: 10.5pt; }
QLabel#sectionLabel, QLabel#paneHead {
    color: palette(placeholder-text); font-size: 8pt; font-weight: 600; letter-spacing: 0.5px; padding-top: 10px;
}
QLabel#paneHead { padding-top: 2px; }
QLabel#fieldLabel { color: palette(placeholder-text); }
QLabel#autoTags { color: palette(placeholder-text); font-size: 8.5pt; }
QLabel#snippet {
    background: rgba(253, 230, 138, 0.18); border-left: 3px solid #d4a017; padding: 6px 8px; border-radius: 3px;
}
QLabel#errorLabel { color: #b42318; }
QLabel#badge {
    padding: 1px 8px; border-radius: 9px; font-size: 8pt;
    border: 1px solid palette(mid); color: palette(placeholder-text);
}
QLabel#badge[kind="ok"] { background: rgba(15, 118, 110, 0.14); color: #0f766e; border-color: transparent; }
QLabel#badge[kind="new"] { background: #0f766e; color: white; border-color: #0f766e; }
QLabel#badge[kind="warn"] { color: #b45309; border-color: #e0b070; }

QPlainTextEdit#titleEdit {
    font-size: 12.5pt; font-weight: 600; background: transparent; border: 1px solid transparent; border-radius: 4px;
}
QPlainTextEdit#titleEdit:hover, QPlainTextEdit#titleEdit:focus { border-color: palette(mid); }
QPlainTextEdit#fieldEdit, QLineEdit#fieldLine {
    background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 2px 3px;
}
QPlainTextEdit#fieldEdit:hover, QLineEdit#fieldLine:hover { border-color: palette(midlight); }
QPlainTextEdit#fieldEdit:focus, QLineEdit#fieldLine:focus { border-color: palette(highlight); background: palette(base); }
QPlainTextEdit#abstractEdit { border: 1px solid palette(midlight); border-radius: 4px; }
QWidget#noteBox { border: 1px solid palette(midlight); border-radius: 5px; }
QPlainTextEdit#noteEdit { background: transparent; border: none; }
QToolButton#noteDel { border: none; color: palette(placeholder-text); font-size: 8pt; }
QToolButton#noteDel:hover { color: #b42318; }
QWidget#attBox { border: 1px solid palette(midlight); border-radius: 5px; }
QWidget#attBox[missing="true"] { border-style: dashed; }
QToolButton#linkBtn { border: none; color: palette(link); padding: 0 4px; }

QFrame#chip { background: palette(base); border: 1px solid palette(mid); border-radius: 10px; }
QFrame#chip:hover { border-color: palette(highlight); }
QToolButton#chipX { border: none; padding: 0 2px; color: palette(placeholder-text); }
QToolButton#chipX:hover { color: #b42318; }
QComboBox#addCombo, QLineEdit#tagInput { border: 1px dashed palette(mid); border-radius: 10px; padding: 1px 8px; }

QToolButton#primaryButton {
    background: #0f766e; color: white; border: 1px solid #0f766e; border-radius: 4px; padding: 4px 14px; font-weight: 600;
}
QToolButton#primaryButton:hover { background: #12857c; }
QToolButton#primaryButton::menu-indicator { image: none; width: 0; }
QToolBar#mainToolbar { spacing: 6px; padding: 4px 8px; }
QWidget#listHead { border-bottom: 1px solid palette(midlight); }
QWidget#unrecRow { border-bottom: 1px solid palette(midlight); }
QLabel#unrecName { font-weight: 600; }
QWidget#pdfBar { border-bottom: 1px solid palette(midlight); }
QTableView#itemsTable { border: none; }
QLabel#attKind {
    font-size: 7.5pt; font-weight: 600; padding: 0 5px; border-radius: 3px;
    border: 1px solid palette(mid); color: palette(placeholder-text);
}
QLabel#attKind[main="true"] { color: #c2410c; border-color: #e8a87c; }
QPushButton#relLink { text-align: left; border: none; padding: 2px 4px; color: palette(link); }
QPushButton#relLink:hover { text-decoration: underline; }
QWidget#missRow { border-bottom: 1px solid palette(midlight); }
QLabel#missTitle { font-weight: 600; }
QGraphicsView#mapView { border: none; }
QTableView#itemsTable::item { padding: 0 6px; }
QTreeWidget#sideTree { border: none; }
QTreeWidget#sideTree::item { padding: 3px 0; }
QListWidget#tagList { border: none; }
"""
