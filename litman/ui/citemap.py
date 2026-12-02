"""Citation map tab: papers of a lab or collection on a timeline, an arrow for each citation,
and the cited papers that are missing from the library."""
import math
import re

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QGraphicsEllipseItem, QGraphicsItem, QGraphicsPathItem, QGraphicsScene,
                               QGraphicsSimpleTextItem, QGraphicsView, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget, QToolButton)

from .widgets import run_bg

TEAL = QColor("#0f766e")
TEAL_LIGHT = QColor("#5eb5ab")
EDGE = QColor(140, 150, 148, 110)
COL_W, ROW_H, TOP = 120, 64, 0


class Edge(QGraphicsPathItem):
    def __init__(self, a, b):
        super().__init__()
        self.a, self.b = a, b
        self.setZValue(-1)
        self.set_active(False)
        self.update_path()

    def set_active(self, on):
        self.setPen(QPen(TEAL if on else EDGE, 2.2 if on else 1.2))
        self.setZValue(1 if on else -1)
        self.active = on
        self.update()

    def update_path(self):
        p1, p2 = self.a.center(), self.b.center()       # citing (later) -> cited (earlier)
        dx = p2.x() - p1.x()
        h = min(0.42 * abs(dx), 300) + 14                 # longer reach, higher arc
        if abs(dx) < 1:                                     # same year: small side loop
            c1, c2 = QPointF(p1.x() + 40, p1.y()), QPointF(p2.x() + 40, p2.y())
        else:
            c1, c2 = QPointF(p1.x(), p1.y() - h), QPointF(p2.x(), p2.y() - h)
        path = QPainterPath(p1)
        path.cubicTo(c1, c2, p2)
        L = path.length()
        pct = path.percentAtLength(max(0.0, L - self.b.r - 1)) if L else 1.0
        end = path.pointAtPercent(pct)
        trimmed = QPainterPath(p1)
        # re-trace up to the target's edge
        steps = 40
        for i in range(1, steps + 1):
            trimmed.lineTo(path.pointAtPercent(pct * i / steps))
        ang = math.radians(-path.angleAtPercent(pct))
        size = 7
        tip = end
        arrow = QPolygonF([tip,
                           tip - QPointF(math.cos(ang - 0.45) * size, math.sin(ang - 0.45) * size),
                           tip - QPointF(math.cos(ang + 0.45) * size, math.sin(ang + 0.45) * size), tip])
        trimmed.addPolygon(arrow)
        self.setPath(trimmed)


class Node(QGraphicsEllipseItem):
    def __init__(self, data, x, y, view):
        r = 9 + 3.2 * math.sqrt(data["cited_in"])
        super().__init__(-r, -r, 2 * r, 2 * r)
        self.r, self.data, self.view = r, data, view
        self.setPos(x, y)
        self.setBrush(QBrush(TEAL if data["cited_in"] else TEAL_LIGHT))
        self.setPen(QPen(QColor("white"), 1.5))
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.edges = []
        tip = f"{re.sub(r'<[^>]+>', '', data['title'] or '')}\n\n{data['first_author']} {data['year']}"
        tip += f"\nCites {data['cites_in']} · cited by {data['cited_in']} here"
        if not data.get("has_oa"):
            tip += "\n(no reference data yet)"
        self.setToolTip(tip)
        label = QGraphicsSimpleTextItem(f"{data['first_author'][:14]} {data['year']}", self)
        f = QFont()
        f.setPointSizeF(8)
        label.setFont(f)
        label.setBrush(view.palette().text())
        br = label.boundingRect()
        label.setPos(-br.width() / 2, r + 2)

    def center(self):
        return self.scenePos()

    def hoverEnterEvent(self, e):
        for ed in self.edges:
            ed.set_active(True)
        self.setPen(QPen(QColor("#f59e0b"), 2.5))
        super().hoverEnterEvent(e)

    def hoverLeaveEvent(self, e):
        for ed in self.edges:
            ed.set_active(False)
        self.setPen(QPen(QColor("white"), 1.5))
        super().hoverLeaveEvent(e)

    def mouseDoubleClickEvent(self, e):
        self.view.nodeActivated.emit(self.data["id"])


class MapView(QGraphicsView):
    nodeActivated = Signal(int)

    def __init__(self):
        super().__init__()
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setObjectName("mapView")

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
            self.scale(f, f)
        else:
            super().wheelEvent(e)


class CitationMap(QWidget):
    selectItem = Signal(int)
    added = Signal()
    status = Signal(str)

    def __init__(self, api, lab=None, collection=None, name="", parent=None):
        super().__init__(parent)
        self.api, self.lab, self.collection, self.name = api, lab, collection, name
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("pdfBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(12, 6, 12, 6)
        t = QLabel(name)
        t.setObjectName("listTitle")
        h.addWidget(t)
        self.summary = QLabel("Loading…")
        self.summary.setObjectName("metaLabel")
        h.addWidget(self.summary)
        h.addStretch(1)
        for txt, f in (("−", 1 / 1.2), ("+", 1.2)):
            b = QToolButton(text=txt)
            b.clicked.connect(lambda _=False, k=f: self.view.scale(k, k))
            h.addWidget(b)
        fit = QToolButton(text="Fit")
        fit.clicked.connect(self.fit)
        h.addWidget(fit)
        rb = QPushButton("Refresh")
        rb.clicked.connect(self.reload)
        h.addWidget(rb)
        v.addWidget(bar)

        split = QSplitter(Qt.Horizontal)
        self.view = MapView()
        self.view.nodeActivated.connect(self.selectItem.emit)
        self.scene = QGraphicsScene(self)
        self.view.setScene(self.scene)
        split.addWidget(self.view)
        side = QWidget()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 8, 10, 8)
        self.miss_title = QLabel("MISSING FROM YOUR LIBRARY")
        self.miss_title.setObjectName("sectionLabel")
        sl.addWidget(self.miss_title)
        self.miss_area = QScrollArea()
        self.miss_area.setWidgetResizable(True)
        self.miss_area.setFrameShape(QScrollArea.NoFrame)
        sl.addWidget(self.miss_area, 1)
        split.addWidget(side)
        split.setSizes([900, 360])
        split.setStretchFactor(0, 1)
        v.addWidget(split, 1)
        self.reload()

    def reload(self):
        self.summary.setText("Loading…")
        run_bg(self.api.get, "/api/network", lab=self.lab, collection=self.collection,
               on_done=self.render, on_error=lambda m: self.summary.setText(m))

    def fit(self):
        r = self.scene.itemsBoundingRect().adjusted(-30, -30, 30, 30)
        self.view.fitInView(r, Qt.KeepAspectRatio)
        if self.view.transform().m11() > 1.2:
            self.view.resetTransform()

    def render(self, net):
        self.scene.clear()
        nodes = net["nodes"]
        years = sorted({n["year"] or "?" for n in nodes})
        col = {y: i for i, y in enumerate(years)}
        stacks = {}
        items = {}
        f = QFont()
        f.setBold(True)
        per_year = {}
        for n in nodes:
            per_year[n["year"] or "?"] = per_year.get(n["year"] or "?", 0) + 1
        base = TOP + max(per_year.values() or [1]) * ROW_H + 4
        for y in years:
            t = self.scene.addSimpleText(y, f)
            t.setBrush(self.palette().placeholderText())
            t.setPos(col[y] * COL_W + 60 - t.boundingRect().width() / 2, base)
        for n in sorted(nodes, key=lambda n: (n["year"] or "?", -n["cited_in"], n["first_author"])):
            y = n["year"] or "?"
            k = stacks.get(y, 0)
            stacks[y] = k + 1
            node = Node(n, col[y] * COL_W + 60, TOP + k * ROW_H, self.view)
            self.scene.addItem(node)
            items[n["id"]] = node
        for s, d in net["edges"]:
            if s in items and d in items:
                e = Edge(items[s], items[d])
                self.scene.addItem(e)
                items[s].edges.append(e)
                items[d].edges.append(e)
        parts = [f"{len(nodes)} papers", f"{len(net['edges'])} citation links"]
        if net.get("outside_citers"):
            parts.append(f"cited by {net['outside_citers']} other papers in your library")
        if net.get("no_refs"):
            parts.append(f"{net['no_refs']} without reference data yet")
        self.summary.setText("  ·  ".join(parts))
        self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-40, -20, 40, 40))
        self.fit()
        self._render_missing(net.get("missing", []))

    def _render_missing(self, missing):
        self.miss_title.setText(f"MISSING FROM YOUR LIBRARY ({len(missing)})" if missing else "MISSING FROM YOUR LIBRARY")
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        if not missing:
            l = QLabel("Nothing missing" if self.lab is not None or self.collection is not None else "")
            l.setObjectName("metaLabel")
            v.addWidget(l)
        for m in missing:
            row = QWidget()
            row.setObjectName("missRow")
            rl = QVBoxLayout(row)
            rl.setContentsMargins(2, 8, 2, 8)
            rl.setSpacing(2)
            title = QLabel(re.sub(r"<[^>]+>", "", m.get("title") or "") or m["oa_id"])
            title.setWordWrap(True)
            title.setObjectName("missTitle")
            rl.addWidget(title)
            meta = " · ".join(x for x in (m.get("authors"), m.get("year"), m.get("journal")) if x)
            sub = QLabel((meta + "  ·  " if meta else "") + f"cited by {m['n']} here")
            sub.setObjectName("metaLabel")
            sub.setWordWrap(True)
            rl.addWidget(sub)
            hb = QHBoxLayout()
            hb.addStretch(1)
            b = QPushButton("Add")
            b.clicked.connect(lambda _=False, mm=m, btn=b: self._add(mm, btn))
            hb.addWidget(b)
            rl.addLayout(hb)
            v.addWidget(row)
        v.addStretch(1)
        self.miss_area.setWidget(w)

    def _add(self, m, btn):
        btn.setEnabled(False)
        btn.setText("Adding…")

        def done(r):
            btn.setText("Added" if r.get("status") == "added" else "Already in library")
            self.added.emit()

        def fail(msg):
            btn.setEnabled(True)
            btn.setText("Add")
            self.status.emit(msg)
        run_bg(self.api.post, "/api/add_missing", {"doi": m.get("doi", ""), "oa_id": m["oa_id"]}, on_done=done, on_error=fail)
