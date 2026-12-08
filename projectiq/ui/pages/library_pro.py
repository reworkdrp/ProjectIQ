"""Premium Asset Library (Pro): advanced filters, smart collections, bulk tagging and large previews with keyboard
browsing. Files are never moved, renamed or modified — tags and collections live in ProjectIQ only."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QInputDialog, QLineEdit, QListView,
                               QMessageBox, QPushButton, QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget)

from ...core import library as lib
from ...core.findings import fmt_bytes
from ...core.licensing import get_license
from ..motion import burst, stagger_in
from ..state import state
from ..theme import C
from ..widgets import (Card, Pill, ProLockedCard, ThumbLabel, button, clear_layout, hbox, label,
                       page_scaffold, vbox)
from .library import AssetDelegate, AssetModel, MeshViewer, _reveal

CATEGORIES = ["Blender", "Resolve", "After Effects", "3D Models", "Materials", "Textures", "HDRIs", "Videos", "Audio",
              "References", "Other"]


class ScaledDelegate(AssetDelegate):
    def __init__(self, size: int = 176):
        super().__init__()
        self.W = self.H = size


class LibraryProPage(QWidget):
    def __init__(self):
        super().__init__()
        self.rows = []
        outer, self.body, right = page_scaffold(
            "Library Pro", "Advanced filters, smart collections, bulk tagging and bigger previews", pro=True)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.content = vbox(spacing=16)
        self.body.addLayout(self.content, 1)
        self._built = None
        state.library_changed.connect(lambda: self._built and self.apply())
        state.license_changed.connect(self.on_show)

    def on_show(self):
        unlocked = get_license().has("library_pro")
        if self._built != unlocked:
            self._build(unlocked)
        if unlocked:
            self._fill_smart()
            self.apply()

    # ------------------------------------------------------------------ layout
    def _build(self, unlocked: bool):
        clear_layout(self.content)
        self._built = unlocked
        if not unlocked:
            self.content.addWidget(ProLockedCard(
                "Premium Asset Library", "Find the right asset in seconds, across every folder you've indexed.",
                ["Advanced filtering by type, format, resolution, size, date and tags",
                 "Smart collections that update themselves",
                 "Bulk tagging of whole result sets",
                 "Bigger previews, 3D model viewer and keyboard browsing",
                 "Duplicate detection and missing-file checks stay free in Library"],
                lambda: (state.navigate.emit("settings"), self.window().pages["settings"].show_section("account"))))
            return
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(self._filters())
        mid = Card(padding=14)
        self.count_lbl = label("", "Muted")
        self.size = QSlider(Qt.Horizontal)
        self.size.setRange(120, 320)
        self.size.setValue(190)
        self.size.setFixedWidth(160)
        self.size.valueChanged.connect(self._resize)
        self.sort = QComboBox()
        for k, t in (("newest", "Newest"), ("oldest", "Oldest"), ("name", "Name"), ("largest", "Largest"),
                     ("resolution", "Resolution"), ("recent", "Recently viewed")):
            self.sort.addItem(t, k)
        self.sort.currentIndexChanged.connect(lambda _: self.apply())
        mid.lay.addLayout(hbox(self.count_lbl, None, label("Preview size", "Faint"), self.size, self.sort, spacing=10))
        self.smart_row = hbox(spacing=6)
        mid.lay.addLayout(self.smart_row)
        self.model = AssetModel()
        self.grid = QListView()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSelectionMode(QListView.ExtendedSelection)
        self.grid.setMouseTracking(True)
        self.delegate = ScaledDelegate(190)
        self.grid.setItemDelegate(self.delegate)
        self.grid.setModel(self.model)
        self.grid.setMinimumHeight(520)
        self.grid.selectionModel().currentChanged.connect(lambda cur, _: self._detail(cur.data(Qt.UserRole)
                                                                                       if cur.isValid() else None))
        mid.lay.addWidget(self.grid, 1)
        tag_in = QLineEdit()
        tag_in.setPlaceholderText("tags, comma separated")
        self.tag_in = tag_in
        self.scope = QComboBox()
        self.scope.addItems(["Selected assets", "All results"])
        mid.lay.addLayout(hbox(label("BULK TAGS", "StatLabel"), tag_in, self.scope,
                               button("Add", icon_name="tag", on_click=lambda: self._bulk(True)),
                               button("Remove", "Ghost", on_click=lambda: self._bulk(False)), spacing=8))
        row.addWidget(mid, 1)
        self.detail_card = Card(padding=14)
        self.detail_card.setFixedWidth(340)
        self.detail_box = vbox(spacing=8)
        self.detail_card.lay.addLayout(self.detail_box)
        self.detail_card.lay.addStretch(1)
        row.addWidget(self.detail_card)
        self.content.addLayout(row, 1)
        self._detail(None)
        stagger_in([mid, self.detail_card])

    def _filters(self) -> QWidget:
        card = Card(padding=14)
        card.setFixedWidth(270)
        self.text = QLineEdit()
        self.text.setPlaceholderText("Search names, paths, tags")
        self.text.returnPressed.connect(self.apply)
        card.lay.addWidget(self.text)
        card.lay.addWidget(label("TYPE", "StatLabel"))
        self.cat_checks = []
        grid = QVBoxLayout()
        grid.setSpacing(3)
        counts = lib.category_counts()
        for cat in CATEGORIES:
            cb = QCheckBox(f"{cat}  ({counts.get(cat, 0)})")
            cb.toggled.connect(lambda _: self.apply())
            self.cat_checks.append((cb, cat))
            grid.addWidget(cb)
        card.lay.addLayout(grid)
        card.lay.addWidget(label("FORMAT", "StatLabel"))
        self.exts = QLineEdit()
        self.exts.setPlaceholderText("e.g. exr, png, blend")
        self.exts.editingFinished.connect(self.apply)
        card.lay.addWidget(self.exts)
        card.lay.addWidget(label("MINIMUM RESOLUTION", "StatLabel"))
        self.min_res = QComboBox()
        for t, v in (("Any", 0), ("1K (1024 px)", 1024), ("2K (2048 px)", 2048), ("4K (4096 px)", 4096),
                     ("8K (8192 px)", 8192)):
            self.min_res.addItem(t, v)
        self.min_res.currentIndexChanged.connect(lambda _: self.apply())
        card.lay.addWidget(self.min_res)
        card.lay.addWidget(label("FILE SIZE (MB)", "StatLabel"))
        self.smin, self.smax = QSpinBox(), QSpinBox()
        for sb in (self.smin, self.smax):
            sb.setRange(0, 1_000_000)
            sb.setSpecialValueText("any")
            sb.valueChanged.connect(lambda _: self.apply())
        card.lay.addLayout(hbox(self.smin, label("to", "Faint"), self.smax, spacing=6))
        card.lay.addWidget(label("MODIFIED", "StatLabel"))
        self.age = QComboBox()
        for t, v in (("Any time", 0), ("Last 7 days", 7), ("Last 30 days", 30), ("Last year", 365)):
            self.age.addItem(t, v)
        self.age.currentIndexChanged.connect(lambda _: self.apply())
        card.lay.addWidget(self.age)
        card.lay.addWidget(label("TAGS", "StatLabel"))
        self.tags_all = QLineEdit()
        self.tags_all.setPlaceholderText("must have all of…")
        self.tags_any = QLineEdit()
        self.tags_any.setPlaceholderText("has any of…")
        for w in (self.tags_all, self.tags_any):
            w.editingFinished.connect(self.apply)
            card.lay.addWidget(w)
        self.untagged = QCheckBox("Untagged only")
        self.favs = QCheckBox("Favourites only")
        self.dups = QCheckBox("Duplicates only")
        for cb in (self.untagged, self.favs, self.dups):
            cb.toggled.connect(lambda _: self.apply())
            card.lay.addWidget(cb)
        card.lay.addSpacing(6)
        card.lay.addLayout(hbox(button("Save as smart collection", "Primary", "star", on_click=self._save_smart),
                                None))
        card.lay.addWidget(button("Clear filters", "Ghost", on_click=self._clear))
        card.lay.addStretch(1)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setWidget(card)
        sa.setFixedWidth(286)
        return sa

    # ------------------------------------------------------------------ filters
    def rules(self) -> dict:
        split = lambda s: [x.strip() for x in s.split(",") if x.strip()]  # noqa: E731
        return {"text": self.text.text().strip(), "categories": [c for cb, c in self.cat_checks if cb.isChecked()],
                "exts": split(self.exts.text()), "min_width": self.min_res.currentData() or None,
                "size_min_mb": self.smin.value() or None, "size_max_mb": self.smax.value() or None,
                "modified_within_days": self.age.currentData() or None, "tags_all": split(self.tags_all.text()),
                "tags_any": split(self.tags_any.text()), "untagged": self.untagged.isChecked(),
                "favourites": self.favs.isChecked(), "duplicates_only": self.dups.isChecked(),
                "sort": self.sort.currentData()}

    def set_rules(self, r: dict):
        widgets = [self.text, self.exts, self.tags_all, self.tags_any, self.min_res, self.smin, self.smax, self.age,
                   self.untagged, self.favs, self.dups, self.sort] + [cb for cb, _ in self.cat_checks]
        for w in widgets:
            w.blockSignals(True)
        self.text.setText(r.get("text") or "")
        self.exts.setText(", ".join(r.get("exts") or []))
        self.tags_all.setText(", ".join(r.get("tags_all") or []))
        self.tags_any.setText(", ".join(r.get("tags_any") or []))
        for cb, cat in self.cat_checks:
            cb.setChecked(cat in (r.get("categories") or []))
        self.min_res.setCurrentIndex(max(0, self.min_res.findData(r.get("min_width") or 0)))
        self.smin.setValue(int(r.get("size_min_mb") or 0))
        self.smax.setValue(int(r.get("size_max_mb") or 0))
        self.age.setCurrentIndex(max(0, self.age.findData(r.get("modified_within_days") or 0)))
        self.untagged.setChecked(bool(r.get("untagged")))
        self.favs.setChecked(bool(r.get("favourites")))
        self.dups.setChecked(bool(r.get("duplicates_only")))
        self.sort.setCurrentIndex(max(0, self.sort.findData(r.get("sort") or "newest")))
        for w in widgets:
            w.blockSignals(False)
        self.apply()

    def _clear(self):
        self.set_rules({})

    def apply(self):
        if not self._built:
            return
        self.rows = list(lib.advanced_search(self.rules()))
        self.model.set_rows(self.rows)
        self.count_lbl.setText(f"{len(self.rows):,} asset(s)" + ("  ·  showing the first 3,000" if
                                                                  len(self.rows) >= 3000 else ""))
        if self.rows:
            self.grid.setCurrentIndex(self.model.index(0))
        else:
            self._detail(None)

    def _resize(self, v: int):
        self.delegate.W = self.delegate.H = v
        self.grid.setGridSize(self.delegate.sizeHint(None, None))
        self.grid.doItemsLayout()

    # ------------------------------------------------------------------ smart collections
    def _fill_smart(self):
        clear_layout(self.smart_row)
        items = lib.smart_collections()
        self.smart_row.addWidget(label("SMART COLLECTIONS", "StatLabel"))
        if not items:
            self.smart_row.addWidget(label("Set filters, then save them as a smart collection.", "Faint"))
        for sc in items:
            b = QPushButton(sc["name"])
            b.setObjectName("Chip")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, r=sc["rules"]: self.set_rules(r))
            b.setContextMenuPolicy(Qt.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _p, c=sc: self._smart_menu(c))
            b.setToolTip("Click to apply · right-click to delete")
            self.smart_row.addWidget(b)
        self.smart_row.addStretch(1)

    def _smart_menu(self, sc: dict):
        if QMessageBox.question(self, "Smart collection", f"Delete the smart collection '{sc['name']}'? "
                                "Your files are not affected.") == QMessageBox.Yes:
            lib.delete_smart_collection(sc["id"])
            self._fill_smart()

    def _save_smart(self):
        name, ok = QInputDialog.getText(self, "Save smart collection", "Name:")
        if ok and name.strip():
            lib.save_smart_collection(name, self.rules())
            self._fill_smart()
            state.toast.emit(f"Smart collection '{name.strip()}' saved", "good")

    # ------------------------------------------------------------------ bulk tags
    def _bulk(self, add: bool):
        tags = [t.strip() for t in self.tag_in.text().split(",") if t.strip()]
        if not tags:
            self.tag_in.setFocus()
            return
        if self.scope.currentIndex() == 1:
            ids = [r["id"] for r in self.rows]
        else:
            ids = [i.data(Qt.UserRole)["id"] for i in self.grid.selectionModel().selectedIndexes()]
        if not ids:
            QMessageBox.information(self, "Bulk tags", "Select some assets first (Ctrl/Shift-click), or choose "
                                    "'All results'.")
            return
        n = lib.bulk_tag(ids, add=tags if add else None, remove=None if add else tags)
        state.toast.emit(f"{'Tagged' if add else 'Untagged'} {n} asset(s)", "good")
        if n:
            burst(self.tag_in, f"{n} asset(s) updated")
        state.library_changed.emit()

    # ------------------------------------------------------------------ detail
    def _detail(self, a):
        clear_layout(self.detail_box)
        if a is None:
            self.detail_box.addWidget(label("Select an asset to see a large preview. Use the arrow keys to browse.",
                                            "Faint", wrap=True))
            return
        lib.touch(a["id"])
        p = Path(a["path"])
        if a["category"] == "3D Models" and p.suffix.lower() in (".obj", ".glb", ".gltf", ".stl"):
            mv = MeshViewer()
            mv.setFixedHeight(260)
            mesh = lib.load_mesh(p)
            if mesh:
                mv.setMesh(mesh, up_z=p.suffix.lower() == ".stl")
            self.detail_box.addWidget(mv)
            self.detail_box.addWidget(label("Drag to rotate · scroll to zoom", "Faint"))
        else:
            th = ThumbLabel(312, 230)
            th.setImage(a["thumb"])
            self.detail_box.addWidget(th)
        self.detail_box.addWidget(label(a["name"], "H2"))
        self.detail_box.addLayout(hbox(Pill(a["category"], C["accent"]), None, spacing=6))
        for k, val in lib.metadata(a).items():
            if k == "Size":
                val = fmt_bytes(val)
            self.detail_box.addLayout(hbox(label(k, "Faint"), None, label(str(val), wrap=True), spacing=8))
        tags = [t for t in (a["tags"] or "").split(",") if t]
        self.detail_box.addWidget(label("TAGS", "StatLabel"))
        self.detail_box.addWidget(label(", ".join(tags) if tags else "No tags yet", "Muted", wrap=True))
        self.detail_box.addLayout(hbox(button("Show in folder", icon_name="folder", on_click=lambda: _reveal(a["path"])),
                                       None))
