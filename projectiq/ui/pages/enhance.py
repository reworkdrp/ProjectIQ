"""Enhance: creative recommendations + AI Scene Doctor (technical data + visual inspection of previews)."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QGridLayout, QMessageBox, QProgressBar,
                               QTextBrowser, QVBoxLayout, QWidget)

from ...core import ai
from ...core.apps import detect_apps
from ...core.db import get_db
from ...core.licensing import get_license
from ...core.optimizer import render_preview
from ...core.paths import data_dir
from ...core.preview import image_stats
from ...core.rules_blender import preview_findings
from ..state import state
from ..theme import APP_COLORS, C, SEV_COLORS
from ..widgets import (Card, IconBadge, IconLabel, Pill, StatTile, ThumbLabel, button, card_header,
                       clear_layout, hbox, label, page_scaffold, run_bg, vbox)

CAT_ICONS = {"Lighting": "sun", "Camera": "image", "Composition": "layers", "Colour": "palette",
             "Atmosphere": "sparkle", "Exposure": "sun", "Contrast": "compare", "Quality": "shield",
             "Motion": "play", "Consistency": "copy", "Editing": "film"}


class EnhancePage(QWidget):
    """mode "enhance": creative recommendations (free) with a shortcut to Scene Doctor.
    mode "doctor": AI Scene Doctor (Pro) — visual inspection of a preview plus an optional AI critique."""

    def __init__(self, mode: str = "enhance"):
        super().__init__()
        self.mode = mode
        self.doctor = mode == "doctor"
        self.report = None
        self.report_id = None
        self.worker = None
        if self.doctor:
            outer, self.body, right = page_scaffold(
                "AI Scene Doctor", "Looks at how your scene actually renders and explains what would improve it",
                pro=True)
        else:
            outer, self.body, right = page_scaffold(
                "Enhance", "Creative recommendations that elevate your work without changing its artistic direction")
        self.picker = QComboBox()
        self.picker.setMinimumWidth(340)
        self.picker.activated.connect(lambda i: self.picker.itemData(i) and self.load(self.picker.itemData(i)))
        right.layout().addWidget(self.picker)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.content = vbox(spacing=16)
        self.body.addLayout(self.content)
        self.body.addStretch(1)
        state.open_enhance.connect(self.load)
        state.reports_changed.connect(self._fill)
        state.license_changed.connect(lambda: self.load(self.report_id) if self.report_id else self._empty())
        self._fill()
        self._empty()

    def _show_locked(self) -> bool:
        if not self.doctor or get_license().has("scene_doctor"):
            return False
        from ..widgets import ProLockedCard
        clear_layout(self.content)
        self.content.addWidget(ProLockedCard(
            "AI Scene Doctor", "Renders a preview of your scene and tells you, specifically, what would make it "
            "look better.",
            ["Measures exposure, contrast, clipping, colour casts and saturation from a real render",
             "Composition and framing checks combined with the technical analysis",
             "Optional written critique from an AI model, using your own API key",
             "Nothing leaves your PC unless you choose to ask the AI"],
            lambda: (state.navigate.emit("settings"), self.window().pages["settings"].show_section("account"))))
        return True

    def on_show(self):
        self._fill()
        if self.report_id is None and self.picker.count() > 1:
            self.picker.setCurrentIndex(1)
            self.load(self.picker.itemData(1))

    def _fill(self):
        self.picker.blockSignals(True)
        self.picker.clear()
        self.picker.addItem("Choose an analysed project…", None)
        rows = get_db().query(
            "SELECT r.id, p.name FROM reports r JOIN projects p ON p.id=r.project_id JOIN (SELECT project_id, "
            "MAX(created_at) m FROM reports WHERE kind='analysis' GROUP BY project_id) x ON x.project_id=r.project_id "
            "AND x.m=r.created_at ORDER BY r.created_at DESC")
        for r in rows:
            self.picker.addItem(r["name"], r["id"])
            if r["id"] == self.report_id:
                self.picker.setCurrentIndex(self.picker.count() - 1)
        self.picker.blockSignals(False)

    def _empty(self):
        if self._show_locked():
            return
        clear_layout(self.content)
        c = Card(padding=28)
        c.add(label("Choose a project", "H2"),
              label(("Scene Doctor inspects a rendered preview of an analysed project. " if self.doctor else
                     "Enhance reviews lighting, composition, camera, materials, colour and atmosphere. ")
                    + "Analyse a project first.", "Muted", wrap=True),
              hbox(button("Analyse a project", "Primary", "analyse", on_click=lambda: state.navigate.emit("analyse")), None))
        self.content.addWidget(c)

    def load(self, rid: int):
        data = get_db().report_data(rid)
        if not data:
            return
        self.report, self.report_id = data, rid
        self._fill()
        if self._show_locked():
            return
        clear_layout(self.content)
        name = Path(data["path"].replace("resolve://", "")).name
        if not self.doctor:
            self.content.addWidget(self._doctor_teaser())
            self._recommendations(data.get("enhance", []))
            return
        self.content.addWidget(self._doctor_card(name))
        self.doctor_out = vbox(spacing=16)
        self.content.addLayout(self.doctor_out)
        prev = get_db().one("SELECT data FROM reports WHERE project_id=(SELECT project_id FROM reports WHERE id=?) "
                            "AND kind='scene_doctor' ORDER BY created_at DESC LIMIT 1", (rid,))
        if prev:
            self._show_doctor(json.loads(prev["data"]), restored=True)

    def _doctor_teaser(self) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(hbox(IconBadge("sparkle", C["accent2"], 40, 21),
                             vbox(hbox(label("AI Scene Doctor", "H2"), Pill("PRO", C["accent2"]), None, spacing=8),
                                  label("Render a preview and get a measured critique of exposure, contrast, colour "
                                        "and composition.", "Faint", wrap=True), spacing=3), None,
                             button("Open Scene Doctor", "Primary", "sparkle", on_click=self._to_doctor),
                             spacing=14))
        return c

    def _to_doctor(self):
        state.navigate.emit("doctor")
        page = self.window().pages.get("doctor")
        if page is not None and self.report_id:
            page.load(self.report_id)

    # ------------------------------------------------------------------ recommendations
    def _recommendations(self, items: list[dict], title: str = "Creative recommendations"):
        card = Card(padding=18)
        card.lay.addLayout(card_header(title, "Suggestions only — nothing is changed automatically"))
        if not items:
            card.lay.addWidget(label("No creative issues detected from the project data. Run Scene Doctor to inspect "
                                     "how the image actually looks.", "Muted", wrap=True))
        groups: dict[str, list] = {}
        for f in items:
            groups.setdefault(f["category"], []).append(f)
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, (cat, fs) in enumerate(sorted(groups.items())):
            gc = QFrame()
            gc.setObjectName("Inset")
            gl = vbox(spacing=10, margins=(14, 14, 14, 14))
            gl.addLayout(hbox(IconBadge(CAT_ICONS.get(cat, "enhance"), C["accent"], 28, 15), label(cat, "H3"), None,
                              spacing=8))
            for f in fs:
                col = SEV_COLORS.get(f["severity"], C["info"])
                dot = label("●")
                dot.setStyleSheet(f"color:{col};font-size:9px")
                gl.addLayout(hbox(dot, label(f["title"], "H3"), None, spacing=6))
                gl.addWidget(label(f["detail"], "Muted", wrap=True, sel=True))
                if f.get("why"):
                    gl.addWidget(label(f["why"], "Faint", wrap=True, sel=True))
                if f.get("recommendation"):
                    gl.addLayout(hbox(IconLabel("enhance", C["accent"], 13),
                                      label(f["recommendation"], wrap=True, sel=True), spacing=6))
            gl.addStretch(1)
            gc.setLayout(gl)
            grid.addWidget(gc, i // 2, i % 2)
        card.lay.addLayout(grid)
        self.content.addWidget(card)

    # ------------------------------------------------------------------ Scene Doctor
    def _doctor_card(self, name: str) -> Card:
        lic = get_license()
        pro = lic.has("scene_doctor")
        c = Card(padding=20)
        app = self.report["app"]
        sub = ("Renders a fast preview from the active camera, inspects exposure, contrast, colour and composition, "
               "and combines it with the technical analysis." if app == "blender" else
               "Inspect an exported still frame (PNG/JPG) together with the project analysis.")
        c.lay.addLayout(hbox(IconBadge("sparkle", C["accent"], 40, 21),
                             vbox(hbox(label("AI Scene Doctor", "H2"), Pill("PRO", C["accent"]), None, spacing=8),
                                  label(sub, "Faint", wrap=True), spacing=3), spacing=14))
        acts = hbox(spacing=8)
        if app == "blender":
            b = button("Render & inspect preview", "Primary", "play", on_click=self.run_doctor)
            b.setEnabled(pro and detect_apps()["blender"]["installed"])
            acts.addWidget(b)
        acts.addWidget(button("Inspect an image…", "Primary" if app != "blender" else None, "image",
                              on_click=self.pick_image))
        acts.itemAt(acts.count() - 1).widget().setEnabled(pro)
        acts.addStretch(1)
        c.lay.addLayout(acts)
        self.d_prog = QProgressBar()
        self.d_prog.setVisible(False)
        self.d_lbl = label("", "Faint")
        self.d_lbl.setVisible(False)
        self.d_lbl.setText = lambda t, _o=self.d_lbl.setText, _l=self.d_lbl: (_o(t), _l.setVisible(bool(t)))
        c.lay.addWidget(self.d_prog)
        c.lay.addWidget(self.d_lbl)
        if not pro:
            c.lay.addLayout(hbox(IconLabel("crown", C["accent"], 15),
                                 label("Scene Doctor is a Pro feature. Your trial has ended — activate a licence in "
                                       "Settings › Account.", "Faint", wrap=True), None,
                                 button("Upgrade", on_click=lambda: (state.navigate.emit("settings"),
                                                                     self.window().pages["settings"].show_section("account"))),
                                 spacing=8))
        return c

    def run_doctor(self):
        if self.worker:
            return
        out = str(data_dir() / "previews" / f"{self.report_id}_{int(time.time())}.png")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        self.d_prog.setVisible(True)
        self.d_prog.setRange(0, 0)
        self.d_lbl.setText("Rendering a quick preview from the active camera (scripts disabled)…")
        path = self.report["path"]

        def job(progress, cancel):
            png = render_preview(path, out, cancel)
            if not png:
                raise RuntimeError("Blender couldn't render a preview. Make sure the scene has an active camera.")
            return png
        self.worker = run_bg(job, self._inspect, self._fail)

    def pick_image(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a rendered or exported frame", str(Path.home()),
                                           "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)")
        if f:
            self._inspect(f)

    def _fail(self, msg):
        self.worker = None
        self.d_prog.setVisible(False)
        self.d_lbl.setText("")
        QMessageBox.warning(self, "Scene Doctor", msg)

    def _inspect(self, png: str):
        self.worker = None
        self.d_prog.setVisible(False)
        self.d_lbl.setText("")
        try:
            stats = image_stats(png)
        except Exception as exc:
            return self._fail(f"Couldn't read the image: {exc}")
        visual = [f.to_dict() for f in preview_findings(stats)]
        result = {"preview": png, "stats": stats, "visual": visual, "ai": None, "created": time.time()}
        self._save(result)
        self._show_doctor(result)

    def _save(self, result: dict):
        db = get_db()
        pid = db.one("SELECT project_id FROM reports WHERE id=?", (self.report_id,))["project_id"]
        db.save_report(pid, {"health": self.report["health"], "counts": {}, **result}, kind="scene_doctor")

    def _show_doctor(self, res: dict, restored: bool = False):
        clear_layout(self.doctor_out)
        c = Card(padding=18)
        c.lay.addLayout(card_header("Visual inspection", "Previous result" if restored else "Measured from the preview"))
        row = hbox(spacing=18)
        th = ThumbLabel(420, 236)
        th.setImage(res.get("preview"))
        row.addWidget(th)
        s = res["stats"]
        g = QGridLayout()
        g.setSpacing(10)
        tiles = [("Brightness", f"{s['mean'] * 100:.0f}%"), ("Contrast", f"{s['contrast']:.2f}"),
                 ("Saturation", f"{s['saturation'] * 100:.0f}%"), ("Clipped highs", f"{s['clip_high'] * 100:.1f}%"),
                 ("Crushed lows", f"{s['clip_low'] * 100:.1f}%"), ("Colour bias", s["cast"].split(" /")[0].title())]
        for i, (k, v) in enumerate(tiles):
            g.addWidget(StatTile(k, v), i // 2, i % 2)
        row.addLayout(g, 1)
        c.lay.addLayout(row)
        vis = res.get("visual", [])
        if not vis:
            c.lay.addWidget(label("No visual problems detected — exposure, contrast and colour look balanced.",
                                  "Muted"))
        for f in vis:
            col = SEV_COLORS.get(f["severity"], C["info"])
            c.lay.addLayout(hbox(IconLabel("good" if f["severity"] == "good" else "info", col, 16),
                                 vbox(label(f["title"], "H3"), label(f"{f['detail']} {f['recommendation']}", "Muted",
                                                                     wrap=True), spacing=2), spacing=10))
        # AI critique
        prov = ai.provider()
        ai_row = hbox(spacing=8)
        ab = button("Ask AI for a full critique", icon_name="sparkle",
                    on_click=lambda: self.ask_ai(res))
        ab.setEnabled(prov.available() and get_license().has("scene_doctor"))
        ai_row.addWidget(ab)
        if not prov.available():
            ai_row.addWidget(label("Add an AI API key in Settings › AI to enable written critiques.", "Faint"))
        ai_row.addStretch(1)
        c.lay.addLayout(ai_row)
        self.ai_box = QTextBrowser()
        self.ai_box.setOpenExternalLinks(True)
        self.ai_box.setVisible(bool(res.get("ai")))
        self.ai_box.setMinimumHeight(260)
        self.ai_box.setStyleSheet(f"QTextBrowser{{background:{C['bg']};border:1px solid {C['border']};"
                                  f"border-radius:8px;padding:12px;color:{C['text']};}}")
        if res.get("ai"):
            self.ai_box.setMarkdown(res["ai"])
        c.lay.addWidget(self.ai_box)
        self.doctor_out.addWidget(c)

    def ask_ai(self, res: dict):
        if self.worker:
            return
        self.d_prog.setVisible(True)
        self.d_prog.setRange(0, 0)
        self.d_lbl.setText("Asking the AI for a critique…")
        summary = ai.summarise_for_ai(self.report)
        summary["visual_inspection"] = {"stats": res["stats"], "findings": [f["title"] for f in res.get("visual", [])]}
        img = res.get("preview")

        def job(progress, cancel):
            return ai.provider().critique(summary, img)

        def done(text):
            self.worker = None
            self.d_prog.setVisible(False)
            self.d_lbl.setText("")
            res["ai"] = text
            self._save(res)
            self._show_doctor(res)
        self.worker = run_bg(job, done, self._fail)
