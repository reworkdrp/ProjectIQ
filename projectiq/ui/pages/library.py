"""Library: local creative asset manager (indexes in place), previews, tags, collections, duplicates, dependencies."""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPen, QPixmap, QPixmapCache, QImage
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout,
                               QHeaderView, QInputDialog, QLineEdit, QListView, QMenu, QMessageBox, QProgressBar,
                               QPushButton, QSplitter, QStackedWidget, QStyledItemDelegate, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget, QStyle, QApplication)

from ...core import library as lib
from ...core.db import get_db
from ...core.findings import fmt_bytes
from .. import icons
from ..state import state
from ..theme import APP_COLORS, C, rgba
from ..widgets import (Card, IconLabel, Pill, ThumbLabel, button, clear_layout, hbox, label, run_bg, vbox,
                       scroll, ago)
from .dashboard import _cat_icon

CAT_ORDER = ["All", "Blender", "Resolve", "After Effects", "3D Models", "Materials", "Textures", "HDRIs",
             "Videos", "Audio", "References", "Other"]
CAT_COLORS = {"Blender": APP_COLORS["blender"], "Resolve": APP_COLORS["resolve"],
              "After Effects": APP_COLORS["aftereffects"], "3D Models": "#3FB8A9", "Materials": "#E2738C",
              "Textures": "#7C7CF8", "HDRIs": "#E0A64B", "Videos": "#5AA6E8", "Audio": "#46A758",
              "References": "#A3A4AD", "Other": "#6E7079"}


# ================================================================ grid model / delegate
class AssetModel(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.rows: list = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        if role == Qt.DisplayRole:
            return r["name"]
        if role == Qt.UserRole:
            return r
        if role == Qt.ToolTipRole:
            return r["path"]
        return None


class AssetDelegate(QStyledItemDelegate):
    W, H = 176, 176

    def sizeHint(self, option, index):
        return QSize(self.W, self.H)

    def paint(self, p: QPainter, option, index):
        r = index.data(Qt.UserRole)
        rect = option.rect.adjusted(5, 5, -5, -5)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        sel = option.state & QStyle.State_Selected
        hov = option.state & QStyle.State_MouseOver
        p.setPen(QPen(QColor(C["accent"] if sel else (C["border2"] if hov else C["border"])), 1.5 if sel else 1))
        p.setBrush(QColor(C["surface2"] if hov or sel else C["surface"]))
        p.drawRoundedRect(QRectF(rect), 9, 9)
        img_r = QRectF(rect.left() + 6, rect.top() + 6, rect.width() - 12, rect.height() - 58)
        path = QPainterPath()
        path.addRoundedRect(img_r, 6, 6)
        p.setClipPath(path)
        p.fillRect(img_r, QColor(C["bg"]))
        pm = None
        if r["thumb"]:
            pm = QPixmapCache.find(r["thumb"])
            if pm is None:
                pm = QPixmap(r["thumb"])
                if not pm.isNull():
                    pm = pm.scaled(int(img_r.width() * 2), int(img_r.height() * 2), Qt.KeepAspectRatioByExpanding,
                                   Qt.SmoothTransformation)
                    QPixmapCache.insert(r["thumb"], pm)
        if pm is not None and not pm.isNull():
            sz = pm.size().scaled(img_r.size().toSize(), Qt.KeepAspectRatioByExpanding)
            tr = QRectF(img_r.center().x() - sz.width() / 2, img_r.center().y() - sz.height() / 2, sz.width(), sz.height())
            p.drawPixmap(tr, pm, QRectF(pm.rect()))
        else:
            col = CAT_COLORS.get(r["category"], C["text3"])
            ip = icons.pixmap(_cat_icon(r["category"]), col, 30)
            p.drawPixmap(QPointF(img_r.center().x() - 15, img_r.center().y() - 15), ip)
            if r["ext"] in (".exr", ".hdr"):
                p.setPen(QColor(C["text3"]))
                f = QFont(p.font()); f.setPixelSize(10); p.setFont(f)
                p.drawText(img_r.adjusted(0, 0, 0, -8), Qt.AlignHCenter | Qt.AlignBottom, r["ext"].upper()[1:])
        p.setClipping(False)
        if r["favourite"]:
            p.drawPixmap(QPointF(img_r.right() - 20, img_r.top() + 5), icons.pixmap("star", "#E0A64B", 15, fill="#E0A64B"))
        f = QFont(p.font())
        f.setPixelSize(12)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(C["text"]))
        tr = QRectF(rect.left() + 10, img_r.bottom() + 7, rect.width() - 20, 16)
        p.drawText(tr, Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(r["name"], Qt.ElideMiddle, int(tr.width())))
        f.setWeight(QFont.Normal)
        f.setPixelSize(11)
        p.setFont(f)
        p.setPen(QColor(C["text3"]))
        sub = r["category"] + (f" · {r['width']}×{r['height']}" if r["width"] else (f" · {fmt_bytes(r['size'])}" if r["size"] else ""))
        p.drawText(QRectF(rect.left() + 10, img_r.bottom() + 24, rect.width() - 20, 14), Qt.AlignLeft | Qt.AlignVCenter, sub)
        p.restore()


# ================================================================ previews
class MeshViewer(QWidget):
    """Interactive turntable preview for OBJ/GLB/glTF/STL (drag to orbit, wheel to zoom)."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(240)
        self.mesh = None
        self.yaw, self.pitch, self.zoom = 0.7, 0.35, 1.0
        self.up_z = False
        self._last = None
        self._img: QImage | None = None
        self.setCursor(Qt.OpenHandCursor)

    def setMesh(self, mesh, up_z=False):
        self.mesh = mesh
        self.up_z = up_z
        self._render()

    def _render(self):
        if not self.mesh:
            self._img = None
            self.update()
            return
        w, h = max(200, self.width()), max(200, self.height())
        im = lib.render_mesh(self.mesh[0], self.mesh[1], size=(w, h), yaw=self.yaw, pitch=self.pitch,
                             bg=_viewer_bg(), up_z=self.up_z)
        if self.zoom != 1.0:
            from PIL import Image
            zw, zh = int(w * self.zoom), int(h * self.zoom)
            im2 = im.resize((zw, zh))
            im = Image.new("RGB", (w, h), (14, 15, 17))
            im.paste(im2, ((w - zw) // 2, (h - zh) // 2))
        data = im.tobytes("raw", "RGB")
        self._img = QImage(data, im.width, im.height, im.width * 3, QImage.Format_RGB888).copy()
        self.update()

    def resizeEvent(self, e):
        QTimer.singleShot(0, self._render)

    def mousePressEvent(self, e):
        self._last = e.position()
        self.setCursor(Qt.ClosedHandCursor)

    def mouseReleaseEvent(self, e):
        self._last = None
        self.setCursor(Qt.OpenHandCursor)

    def mouseMoveEvent(self, e):
        if self._last is None:
            return
        d = e.position() - self._last
        self._last = e.position()
        self.yaw += d.x() * 0.012
        self.pitch = max(-1.4, min(1.4, self.pitch + d.y() * 0.012))
        self._render()

    def wheelEvent(self, e):
        self.zoom = max(0.4, min(2.5, self.zoom * (1.1 if e.angleDelta().y() > 0 else 0.9)))
        self._render()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 8, 8)
        p.setClipPath(path)
        p.fillRect(self.rect(), QColor(C["bg"]))
        if self._img:
            p.drawImage(QRectF(self.rect()), self._img)
            p.setPen(QColor(C["text3"]))
            p.drawText(self.rect().adjusted(10, 0, 0, -8), Qt.AlignLeft | Qt.AlignBottom, "Drag to orbit · scroll to zoom")


# ================================================================ page
class LibraryPage(QWidget):
    def __init__(self):
        super().__init__()
        self.current = None
        self.worker = None
        self.mode = "grid"
        self.filter = {"category": "All", "favourites": False, "tag": None, "collection": None}
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._sidebar())

        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(28, 24, 20, 20)
        cl.setSpacing(14)
        from ..fx import TitleLabel
        from ..nav import switch
        head_col = vbox(TitleLabel("Library"), label("Your assets, indexed where they live", "Muted"), spacing=4)
        head_col.addStretch(1)
        head_col.addSpacing(6)
        head_col.addWidget(switch("library"), 0, Qt.AlignLeft)
        from ..relics import Relic
        self.relic = Relic("Library")
        head = hbox(head_col, None, spacing=8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search names, paths and tags…")
        self.search.addAction(icons.icon("search", C["text3"]), QLineEdit.LeadingPosition)
        self.search.setMinimumWidth(220)
        self.search.textChanged.connect(lambda _: self._search_timer.start(180))
        self._search_timer = QTimer(self, singleShot=True, timeout=self.reload)
        self.sort = QComboBox()
        self.sort.addItems(["Newest", "Name", "Largest"])
        self.sort.currentIndexChanged.connect(self.reload)
        side = vbox(spacing=2)
        side.addWidget(self.relic, 0, Qt.AlignRight)
        side.addLayout(hbox(self.search, self.sort, spacing=8))
        head.addLayout(side)
        cl.addLayout(head)
        from ..motion import LiquidProgress
        self.scan_bar = LiquidProgress()
        self.scan_bar.setVisible(False)
        self.scan_lbl = label("", "Faint")
        self.scan_lbl.setVisible(False)
        cl.addWidget(self.scan_bar)
        cl.addWidget(self.scan_lbl)
        self.count_lbl = label("", "Faint")
        cl.addWidget(self.count_lbl)

        self.views = QStackedWidget()
        # grid
        self.model = AssetModel()
        self.grid = QListView()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSpacing(4)
        self.grid.setMouseTracking(True)
        self.grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.grid.setModel(self.model)
        self.grid.setItemDelegate(AssetDelegate())
        self.grid.selectionModel().currentChanged.connect(lambda cur, _: self.show_detail(cur.data(Qt.UserRole)))
        self.grid.doubleClicked.connect(lambda i: self._open(i.data(Qt.UserRole)))
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._context)
        self.views.addWidget(self.grid)
        self.empty = QWidget()
        el = vbox(None, label("No assets here yet", "H2"),
                  label("Add the folders where you keep projects, textures, models, HDRIs and footage. ProjectIQ "
                        "indexes them in place and never moves or modifies your files.", "Muted", wrap=True),
                  hbox(button("Add folder", "Primary", "folder-plus", on_click=self.add_folder), None), None, spacing=10)
        self.empty.setLayout(el)
        self.views.addWidget(self.empty)
        self.dup_widget = QWidget()
        self.dup_l = vbox(spacing=10)
        self.dup_widget.setLayout(self.dup_l)
        self.views.addWidget(scroll(self.dup_widget))
        self.dep_widget = self._deps_view()
        self.views.addWidget(self.dep_widget)
        cl.addWidget(self.views, 1)
        root.addWidget(center, 1)

        self.detail = QFrame()
        self.detail.setObjectName("Sidebar")
        self.detail.setStyleSheet(f"QFrame#Sidebar{{border-left:1px solid {C['border']};border-right:none;}}")
        self.detail.setFixedWidth(340)
        self.detail_l = QVBoxLayout(self.detail)
        self.detail_l.setContentsMargins(18, 22, 18, 18)
        self.detail_l.setSpacing(12)
        root.addWidget(self.detail)
        self.show_detail(None)

        state.library_changed.connect(self.refresh_all)
        self.refresh_all()

    # ------------------------------------------------------------------ sidebar
    def _sidebar(self) -> QWidget:
        f = QFrame()
        f.setObjectName("Sidebar")
        f.setStyleSheet(f"QFrame#Sidebar{{background:{C['bg']};border-right:1px solid {C['border']};}}")
        f.setFixedWidth(230)
        inner = QWidget()
        self.side_l = QVBoxLayout(inner)
        self.side_l.setContentsMargins(12, 24, 12, 12)
        self.side_l.setSpacing(2)
        v = QVBoxLayout(f)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(scroll(inner))
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        return f

    def _side_btn(self, text: str, ic: str, color: str, count: int | None, fn, checked=False) -> QPushButton:
        b = QPushButton(f"  {text.replace('&', '&&')}" + (f"   {count:,}" if count is not None else ""))
        b.setObjectName("ListItem")
        b.setCheckable(True)
        b.setChecked(checked)
        b.setIcon(icons.icon(ic, color))
        b.setIconSize(icons.qsize(15))
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(fn)
        self.nav.addButton(b)
        self.side_l.addWidget(b)
        return b

    def _build_side(self):
        for b in self.nav.buttons():
            self.nav.removeButton(b)
        clear_layout(self.side_l)
        counts = lib.category_counts()
        total = sum(counts.values())
        f = self.filter
        sel_key = ("cat", f["category"]) if not (f["favourites"] or f["tag"] or f["collection"]) and self.mode == "grid" else None
        self.side_l.addWidget(label("BROWSE", "SectionLabel"))
        self.side_l.addSpacing(4)
        for cat in CAT_ORDER:
            n = total if cat == "All" else counts.get(cat, 0)
            if cat != "All" and not n:
                continue
            self._side_btn(cat, "layers" if cat == "All" else _cat_icon(cat), CAT_COLORS.get(cat, C["text2"]), n,
                           lambda _=False, c=cat: self._set(category=c), sel_key == ("cat", cat))
        self.side_l.addSpacing(10)
        self.side_l.addWidget(label("ORGANISE", "SectionLabel"))
        self.side_l.addSpacing(4)
        nfav = get_db().one("SELECT COUNT(*) n FROM assets WHERE favourite=1")["n"]
        self._side_btn("Favourites", "star", "#E0A64B", nfav, lambda: self._set(favourites=True),
                       f["favourites"] and self.mode == "grid")
        self._side_btn("Duplicates", "copy", C["text2"], None, self.show_duplicates, self.mode == "dups")
        self._side_btn("Project dependencies", "link", C["text2"], None, self.show_deps, self.mode == "deps")
        self.side_l.addSpacing(10)
        self.side_l.addLayout(hbox(label("COLLECTIONS", "SectionLabel"), None,
                                   button("", "Ghost", "plus", on_click=self.new_collection, tip="New collection")))
        for c in lib.collections():
            b = self._side_btn(c["name"], "folder", C["text2"], c["n"], lambda _=False, cid=c["id"]: self._set(collection=cid),
                               f["collection"] == c["id"] and self.mode == "grid")
            b.setContextMenuPolicy(Qt.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _p, cid=c["id"], name=c["name"]: self._collection_menu(cid, name))
        tags = lib.all_tags()
        if tags:
            self.side_l.addSpacing(10)
            self.side_l.addWidget(label("TAGS", "SectionLabel"))
            for t in tags[:40]:
                self._side_btn(t, "tag", C["text3"], None, lambda _=False, tg=t: self._set(tag=tg),
                               f["tag"] == t and self.mode == "grid")
        self.side_l.addSpacing(10)
        self.side_l.addLayout(hbox(label("FOLDERS", "SectionLabel"), None,
                                   button("", "Ghost", "folder-plus", on_click=self.add_folder, tip="Add folder")))
        for r in get_db().query("SELECT * FROM library_roots ORDER BY path"):
            row = QWidget()
            rl = hbox(IconLabel("folder", C["text3"], 14),
                      label(_short(r["path"], 22), "Faint"), None,
                      button("", "Ghost", "refresh", on_click=lambda _=False, rid=r["id"]: self.scan(rid), tip="Rescan"),
                      button("", "Ghost", "x", on_click=lambda _=False, rid=r["id"], p=r["path"]: self.remove_root(rid, p),
                             tip="Remove from library (files are not deleted)"), spacing=4, margins=(8, 0, 0, 0))
            row.setLayout(rl)
            row.setToolTip(r["path"] + (f"\nLast scan: {ago(r['last_scan'])}" if r["last_scan"] else ""))
            self.side_l.addWidget(row)
        self.side_l.addStretch(1)

    def _set(self, category="All", favourites=False, tag=None, collection=None):
        self.mode = "grid"
        self.filter = {"category": category, "favourites": favourites, "tag": tag, "collection": collection}
        self.reload()

    # ------------------------------------------------------------------ data
    def on_show(self):
        self.refresh_all()

    def refresh_all(self):
        self._build_side()
        if self.mode == "grid":
            self.reload()
        elif self.mode == "dups":
            self.show_duplicates()
        else:
            self._fill_dep_projects()

    def reload(self):
        f = self.filter
        rows = lib.search(self.search.text().strip(), f["category"], f["favourites"], f["tag"], f["collection"])
        key = self.sort.currentText()
        if key == "Name":
            rows = sorted(rows, key=lambda r: r["name"].lower())
        elif key == "Largest":
            rows = sorted(rows, key=lambda r: -r["size"])
        self.model.set_rows(rows)
        total = get_db().one("SELECT COUNT(*) n FROM assets")["n"]
        self.views.setCurrentIndex(0 if total else 1)
        self.count_lbl.setText(f"{len(rows):,} asset(s)" + ("" if len(rows) < 2000 else " (showing first 2,000 — refine your search)"))
        self._build_side()

    # ------------------------------------------------------------------ folders / scanning
    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Add a folder to your library")
        if d:
            self.scan(lib.add_root(d))

    def remove_root(self, rid, path):
        if QMessageBox.question(self, "Remove folder", f"Stop indexing {path}?\n\nYour files are not touched.") \
                == QMessageBox.Yes:
            lib.remove_root(rid)
            state.library_changed.emit()

    def scan(self, rid: int):
        if self.worker:
            state.toast.emit("A scan is already running.", "info")
            return
        self.scan_bar.setVisible(True)
        self.scan_lbl.setVisible(True)
        self.scan_bar.setValue(0)

        def prog(v, m):
            self.scan_bar.setValue(v)
            self.scan_lbl.setText(m)

        def done(res):
            self.worker = None
            self.scan_bar.setVisible(False)
            self.scan_lbl.setVisible(False)
            state.library_changed.emit()
            if res:
                state.toast.emit(f"Indexed {res['files']:,} files · {res['added']} new · {res['removed']} removed", "good")
                state.notify.emit("Library updated", f"{res['files']:,} files indexed")

        def fail(msg):
            self.worker = None
            self.scan_bar.setVisible(False)
            self.scan_lbl.setVisible(False)
            QMessageBox.warning(self, "Scan failed", msg)
        self.worker = run_bg(lib.scan_root, done, fail, prog, rid)

    # ------------------------------------------------------------------ detail panel
    def show_detail(self, a):
        clear_layout(self.detail_l)
        self.current = a
        if a is None:
            self.detail_l.addWidget(label("Details", "H2"))
            self.detail_l.addWidget(label("Select an asset to preview it, inspect metadata, tag it or add it to a "
                                          "collection.", "Faint", wrap=True))
            self.detail_l.addStretch(1)
            return
        lib.touch(a["id"])
        p = Path(a["path"])
        cat = a["category"]
        ext = a["ext"]
        if cat == "3D Models" and ext in (".obj", ".glb", ".gltf", ".stl"):
            mv = MeshViewer()
            mv.setMinimumHeight(250)
            self.detail_l.addWidget(mv)
            run_bg(lambda progress, cancel: lib.load_mesh(p, 120000), lambda m: mv.setMesh(m, ext == ".stl") if m else None)
        else:
            th = ThumbLabel(304, 210)
            th.setImage(a["thumb"], _cat_icon(cat), CAT_COLORS.get(cat, C["text3"]))
            self.detail_l.addWidget(th)
        self.detail_l.addLayout(hbox(label(_short(a["name"], 30), "H2"), None,
                                     self._fav_btn(a), spacing=6))
        self.detail_l.addWidget(Pill(cat, CAT_COLORS.get(cat, C["text2"])))
        md = lib.metadata(a)
        mw = QFrame()
        mw.setObjectName("Inset")
        ml = vbox(spacing=6, margins=(12, 10, 12, 10))
        for k, v in md.items():
            if k == "Name":
                continue
            if k == "Size":
                v = fmt_bytes(v) if v else "—"
            ml.addLayout(hbox(label(k, "Faint"), None, label(_short(str(v), 32), sel=True), spacing=8))
        mw.setLayout(ml)
        self.detail_l.addWidget(mw)
        # tags
        self.detail_l.addWidget(label("TAGS", "StatLabel"))
        tag_edit = QLineEdit(a["tags"].replace(",", ", "))
        tag_edit.setPlaceholderText("e.g. wood, hero, client-x")
        tag_edit.editingFinished.connect(lambda: (lib.set_tags(a["id"], tag_edit.text().split(",")),
                                                  self._build_side()))
        self.detail_l.addWidget(tag_edit)
        # actions
        exists = p.exists() or cat == "Materials"
        acts = vbox(spacing=6)
        if cat == "Materials" and a["meta"]:
            maps = json.loads(a["meta"])
            for k, v in maps.items():
                acts.addLayout(hbox(label(k, "Faint"), None, label(_short(Path(v).name, 26)), spacing=6))
        if cat in ("Blender", "Resolve", "After Effects") and ext in (".blend", ".drp", ".aep", ".aepx"):
            acts.addWidget(button("Analyse project", "Primary", "analyse",
                                  on_click=lambda: state.analyse_path.emit(a["path"])))
        if cat != "Materials":
            acts.addWidget(button("Open", icon_name="external", on_click=lambda: self._open(a)))
        acts.addWidget(button("Show in folder", icon_name="folder", on_click=lambda: _reveal(a["path"])))
        acts.addWidget(button("Add to collection…", icon_name="plus", on_click=lambda: self._add_to_collection([a["id"]])))
        if not exists:
            acts.addWidget(label("⚠ This file is no longer at its indexed location. Rescan the folder.", "Faint", wrap=True))
        self.detail_l.addLayout(acts)
        self.detail_l.addStretch(1)

    def _fav_btn(self, a):
        b = QPushButton()
        b.setObjectName("Ghost")
        b.setIcon(icons.icon("star", "#E0A64B" if a["favourite"] else C["text3"]))
        b.setIconSize(icons.qsize(18))
        b.setToolTip("Favourite")

        def toggle():
            lib.set_favourite(a["id"], not a["favourite"])
            row = get_db().one("SELECT * FROM assets WHERE id=?", (a["id"],))
            self.reload()
            self.show_detail(row)
        b.clicked.connect(toggle)
        return b

    def _open(self, a):
        if a and a["category"] != "Materials" and os.path.exists(a["path"]):
            QDesktopServices.openUrl(QUrl.fromLocalFile(a["path"]))

    def _context(self, pos):
        idxs = self.grid.selectionModel().selectedIndexes()
        if not idxs:
            return
        rows = [i.data(Qt.UserRole) for i in idxs]
        m = QMenu(self)
        m.addAction("Add to favourites", lambda: [lib.set_favourite(r["id"], True) for r in rows] and None or self.reload())
        m.addAction("Remove from favourites", lambda: [lib.set_favourite(r["id"], False) for r in rows] and None or self.reload())
        m.addAction("Add to collection…", lambda: self._add_to_collection([r["id"] for r in rows]))
        m.addAction("Add tag…", lambda: self._bulk_tag(rows))
        m.addSeparator()
        m.addAction("Show in folder", lambda: _reveal(rows[0]["path"]))
        m.exec(self.grid.viewport().mapToGlobal(pos))

    def _bulk_tag(self, rows):
        t, ok = QInputDialog.getText(self, "Add tag", "Tag to add to selected assets:")
        if ok and t.strip():
            for r in rows:
                lib.set_tags(r["id"], r["tags"].split(",") + [t])
            self.reload()

    # ------------------------------------------------------------------ collections
    def new_collection(self):
        name, ok = QInputDialog.getText(self, "New collection", "Collection name:")
        if ok and name.strip():
            lib.create_collection(name.strip())
            self._build_side()

    def _add_to_collection(self, ids):
        cols = lib.collections()
        names = [c["name"] for c in cols] + ["+ New collection…"]
        name, ok = QInputDialog.getItem(self, "Add to collection", "Collection:", names, 0, False)
        if not ok:
            return
        if name == "+ New collection…":
            name, ok = QInputDialog.getText(self, "New collection", "Collection name:")
            if not ok or not name.strip():
                return
            lib.create_collection(name.strip())
            cols = lib.collections()
        cid = next(c["id"] for c in cols if c["name"] == name.strip())
        lib.add_to_collection(cid, ids)
        self._build_side()
        state.toast.emit(f"Added {len(ids)} asset(s) to {name}", "good")

    def _collection_menu(self, cid, name):
        m = QMenu(self)
        m.addAction(f"Delete collection “{name}”", lambda: (lib.delete_collection(cid), self._set()))
        m.exec(self.cursor().pos())

    # ------------------------------------------------------------------ duplicates
    def show_duplicates(self):
        self.mode = "dups"
        clear_layout(self.dup_l)
        groups = lib.duplicates()
        waste = sum(g[0]["size"] * (len(g) - 1) for g in groups)
        self.count_lbl.setText(f"{len(groups)} duplicate group(s) · {fmt_bytes(waste)} could be reclaimed")
        self.dup_l.addWidget(label("Duplicates are detected by size and content fingerprint. ProjectIQ never deletes "
                                   "files — review and remove them yourself if you wish.", "Faint", wrap=True))
        for g in groups[:300]:
            c = Card(padding=12, spacing=6)
            c.lay.addLayout(hbox(label(g[0]["name"], "H3"), None, Pill(f"{len(g)} copies", C["warning"]),
                                 label(fmt_bytes(g[0]["size"]) + " each", "Faint"), spacing=8))
            for r in g:
                c.lay.addLayout(hbox(label(r["path"], "Mono", sel=True), None,
                                     button("Show", "Ghost", "folder", on_click=lambda _=False, pth=r["path"]: _reveal(pth)),
                                     spacing=6))
            self.dup_l.addWidget(c)
        if not groups:
            self.dup_l.addWidget(label("No duplicates found.", "Muted"))
        self.dup_l.addStretch(1)
        self.views.setCurrentIndex(2)
        self._build_side()

    # ------------------------------------------------------------------ dependencies
    def _deps_view(self) -> QWidget:
        w = QWidget()
        l = vbox(spacing=12)
        self.dep_combo = QComboBox()
        self.dep_combo.currentIndexChanged.connect(self._show_project_deps)
        l.addLayout(hbox(label("Project", "H3"), self.dep_combo, None, spacing=10))
        self.dep_summary = label("", "Muted")
        l.addWidget(self.dep_summary)
        self.dep_table = QTableWidget(0, 4)
        self.dep_table.setHorizontalHeaderLabels(["Status", "Type", "File", "Found in library"])
        self.dep_table.verticalHeader().setVisible(False)
        self.dep_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.dep_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.dep_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.dep_table.cellDoubleClicked.connect(self._dep_clicked)
        l.addWidget(self.dep_table, 1)
        l.addWidget(label("Double-click a row to show the file (or the library match for a missing file) in Explorer.",
                          "Faint"))
        w.setLayout(l)
        return w

    def show_deps(self):
        self.mode = "deps"
        self._fill_dep_projects()
        self.views.setCurrentIndex(3)
        self._build_side()

    def _fill_dep_projects(self):
        self.dep_combo.blockSignals(True)
        self.dep_combo.clear()
        for p in get_db().query("SELECT p.* FROM projects p WHERE EXISTS (SELECT 1 FROM reports r WHERE "
                                "r.project_id=p.id AND r.kind='analysis') ORDER BY last_opened DESC"):
            self.dep_combo.addItem(p["name"], p["id"])
        self.dep_combo.blockSignals(False)
        self._show_project_deps()

    def _show_project_deps(self, *_):
        pid = self.dep_combo.currentData()
        self.dep_table.setRowCount(0)
        if not pid:
            self.dep_summary.setText("Analyse a project to see which textures, models and footage it uses.")
            self.count_lbl.setText("")
            return
        rep = get_db().latest_report(pid)
        deps = lib.project_dependencies(rep[1]) if rep else []
        missing = sum(1 for d in deps if not d["exists"])
        self.dep_summary.setText(f"{len(deps)} external file(s) · {missing} missing")
        self.count_lbl.setText("")
        self.dep_table.setRowCount(len(deps))
        for i, d in enumerate(sorted(deps, key=lambda d: d["exists"])):
            st = QTableWidgetItem("OK" if d["exists"] else "Missing")
            st.setForeground(QColor(C["good"] if d["exists"] else C["critical"]))
            self.dep_table.setItem(i, 0, st)
            self.dep_table.setItem(i, 1, QTableWidgetItem(d["type"]))
            fi = QTableWidgetItem(d["path"])
            fi.setData(Qt.UserRole, d["path"])
            self.dep_table.setItem(i, 2, fi)
            cand = d.get("candidates") or []
            ci = QTableWidgetItem(cand[0] if cand else ("—" if d["exists"] else "Not in library"))
            ci.setData(Qt.UserRole, cand[0] if cand else None)
            self.dep_table.setItem(i, 3, ci)

    def _dep_clicked(self, row, col):
        cand = self.dep_table.item(row, 3).data(Qt.UserRole)
        path = self.dep_table.item(row, 2).data(Qt.UserRole)
        target = path if os.path.exists(path) else cand
        if target:
            _reveal(target)


def _short(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n // 2 - 1] + "…" + s[-(n // 2):]


def _reveal(path: str):
    if sys.platform == "win32" and os.path.exists(path):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))


def _viewer_bg() -> tuple:
    c = QColor(C["surface2"])
    return (c.red(), c.green(), c.blue())
