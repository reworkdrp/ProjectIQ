"""Enhance: creative recommendations + AI Scene Doctor (technical data + visual inspection of previews)."""
from __future__ import annotations

import json
import time
from pathlib import Path


from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QGridLayout, QMessageBox,
                               QVBoxLayout, QWidget)

from ...core import ai
from ...core.apps import detect_apps
from ...core.db import get_db
from ...core.licensing import get_license
from ...core.optimizer import render_preview
from ...core.paths import data_dir
from ...core.preview import compare_image_stats, image_stats
from ...core.rules_blender import preview_findings
from ..paywall import require_pro
from ..nav import switch
from ..state import state
from ..theme import C, SEV_COLORS
from ..ai_ui import answer_view, ask_consent, provider_status
from ..motion import LiquidProgress, burst
from ..widgets import (Card, IconBadge, IconLabel, Pill, StatTile, ThumbLabel, button, card_header,
                       clear_layout, hbox, label, page_scaffold, SubNav, pro_tag, run_bg, vbox)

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
        self.last_result = None
        self._then_ai = False
        if self.doctor:
            outer, self.body, right = page_scaffold(
                "Scene Doctor", "Free: Scene Check measures your render · Pro: AI Scene Doctor critiques it",
                pro=False, switch=switch("doctor"))
        else:
            outer, self.body, right = page_scaffold(
                "Recommendations", "Creative suggestions that elevate your work without changing its artistic "
                                   "direction", switch=switch("recommend"))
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
        state.license_changed.connect(self._on_license)
        self._fill()
        self._empty()


    def _on_license(self):
        if self.report_id:
            self.load(self.report_id)
        else:
            self._empty()
    def _show_locked(self) -> bool:
        """Scene Doctor's measured check is free; only its AI features are Pro, so the page itself never locks."""
        return False

    @staticmethod
    def _fresh(rid) -> bool:
        """Only a project analysed in this session opens by itself; after a restart the page starts empty."""
        row = get_db().one("SELECT created_at FROM reports WHERE id=?", (rid,)) if rid else None
        return bool(row and row["created_at"] and float(row["created_at"]) >= state.started)

    def on_show(self):
        self._fill()
        if self.report_id is None and self.picker.count() > 1 and self._fresh(self.picker.itemData(1)):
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
        self.last_result = None
        self._then_ai = False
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
                             vbox(hbox(label("AI Scene Doctor", "H2"), None, spacing=8),
                                  label("Free: measure exposure, contrast, clipping and colour from a render. Pro: an "
                                        "AI critique and before/after comparison.", "Faint", wrap=True), spacing=3),
                             None,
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
    def _doctor_card(self, name: str) -> QWidget:
        """Two clearly separate offers: the FREE scene check and the PRO AI Scene Doctor."""
        pro = get_license().has("scene_doctor_ai")
        app = self.report["app"]
        holder = QWidget()
        outer = vbox(spacing=10)
        holder.setLayout(outer)
        row = hbox(spacing=14)
        # ---- FREE
        free = Card(padding=20)
        free.lay.addLayout(hbox(IconBadge("good", C["good"], 40, 21),
                                vbox(hbox(label("Scene Check", "H2"), Pill("FREE", C["good"]), None, spacing=8),
                                     label("Measures exposure, contrast, clipping, saturation and colour bias of a "
                                           "render, and explains what to adjust.", "Faint", wrap=True), spacing=3),
                                spacing=14))
        acts = hbox(spacing=8)
        if app == "blender":
            b = button("Render & check", "Primary", "play", on_click=self.run_doctor)
            b.setEnabled(detect_apps()["blender"]["installed"])
            if not b.isEnabled():
                b.setToolTip("Blender wasn't found. Set its location in Settings › Connected apps.")
            acts.addWidget(b)
        acts.addWidget(button("Check a render…", "Primary" if app != "blender" else None, "upload",
                              on_click=self.pick_image))
        acts.addStretch(1)
        free.lay.addLayout(acts)
        row.addWidget(free, 1)
        # ---- PRO
        paid = Card(padding=20)
        paid.lay.addLayout(hbox(IconBadge("sparkle", C["accent2"], 40, 21),
                                vbox(hbox(label("AI Scene Doctor", "H2"), pro_tag(), None, spacing=8),
                                     label("An AI art-director critique of lighting, composition, colour grading, "
                                           "materials and atmosphere — plus before/after comparison.", "Faint",
                                           wrap=True), spacing=3), spacing=14))
        pacts = hbox(spacing=8)
        lock = "" if pro else "🔒 "
        pacts.addWidget(button(lock + "AI critique", "Primary" if pro else None, "sparkle",
                               on_click=self.ai_from_card))
        pacts.addWidget(button(lock + "Compare before / after…", icon_name="compare",
                               on_click=lambda: self.compare_with(self.last_result)))
        pacts.addStretch(1)
        paid.lay.addLayout(pacts)
        row.addWidget(paid, 1)
        outer.addLayout(row)
        self.d_prog = LiquidProgress()
        self.d_prog.setVisible(False)
        self.d_lbl = label("", "Faint")
        self.d_lbl.setVisible(False)
        self.d_lbl.setText = lambda t, _o=self.d_lbl.setText, _l=self.d_lbl: (_o(t), _l.setVisible(bool(t)))
        outer.addWidget(self.d_prog)
        outer.addWidget(self.d_lbl)
        return holder

    def ai_from_card(self):
        if not require_pro("scene_doctor_ai", self):
            return
        if self.last_result:
            self.ask_ai(self.last_result)
            return
        # no render checked yet: get one first, then run the critique on it
        self._then_ai = True
        if self.report["app"] == "blender" and detect_apps()["blender"]["installed"]:
            self.run_doctor()
        else:
            self.pick_image()
            if self.worker is None and not self.last_result:
                self._then_ai = False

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
        if getattr(self, "_then_ai", False):
            self._then_ai = False
            self.ask_ai(result)

    def _save(self, result: dict):
        db = get_db()
        pid = db.one("SELECT project_id FROM reports WHERE id=?", (self.report_id,))["project_id"]
        db.save_report(pid, {"health": self.report["health"], "counts": {}, **result}, kind="scene_doctor")

    def _show_doctor(self, res: dict, restored: bool = False):
        self.last_result = res
        clear_layout(self.doctor_out)
        c = Card(padding=18)
        c.lay.addLayout(card_header("Scene Check result", "Previous result" if restored else
                                    "Measured from the render (free)"))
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
        # ---- Pro: AI critique and before/after comparison
        pro = get_license().has("scene_doctor_ai")
        prov = ai.provider()
        ai_row = hbox(spacing=8)
        lock = "" if pro else "🔒 "
        ab = button(lock + "AI critique", "Primary" if pro else None, "sparkle", on_click=lambda: self.ask_ai(res))
        cb = button(lock + "Compare before / after…", icon_name="compare", on_click=lambda: self.compare_with(res))
        ai_row.addWidget(ab)
        ai_row.addWidget(cb)
        ai_row.addWidget(pro_tag())
        if not pro:
            ai_row.addWidget(label("AI Scene Doctor is part of ProjectIQ Pro.", "Faint"))
        ai_row.addStretch(1)
        c.lay.addLayout(ai_row)
        if pro and not prov.available():
            c.lay.addWidget(provider_status())
        self.ai_box = answer_view(res.get("ai") or "", 260)
        self.ai_box.setVisible(bool(res.get("ai")))
        c.lay.addWidget(self.ai_box)
        self.doctor_out.addWidget(c)

    def ask_ai(self, res: dict):
        if self.worker or not require_pro("scene_doctor_ai", self):
            return
        problem = ai.validate_project_file((self.report or {}).get("path", ""), (self.report or {}).get("app"))
        if problem:
            QMessageBox.information(self, "AI Scene Doctor", problem)
            return
        from ..ai_ui import ensure_ai
        if not ensure_ai(self):
            return
        visual = {"stats": res["stats"], "findings": [f["title"] for f in res.get("visual", [])]}
        img = res.get("preview") if res.get("preview") and Path(res["preview"]).exists() else None
        preview = ai.payload_preview({"report": ai.summarise_for_ai(self.report), "visual_inspection": visual},
                                     [img] if img else None)
        if not ask_consent(self, "Scene Doctor will ask the AI for a critique of this render.", preview):
            return
        self.d_prog.setVisible(True)
        self.d_prog.setRange(0, 0)
        self.d_lbl.setText("The AI is studying your render…")
        report = self.report

        def writing(text):
            self.d_lbl.setText(f"The AI is writing its critique… {len(text.split())} words so far")

        def done(text):
            self.worker = None
            self.d_prog.setVisible(False)
            self.d_lbl.setText("")
            res["ai"] = text
            self._save(res)
            self._show_doctor(res)
            state.toast.emit("AI critique ready", "good")
            burst(self.ai_box, "AI critique ready")
        from ..ai_ui import stream_bg
        self.worker = stream_bg(lambda: ai.scene_critique(report, visual, img), writing, done, self._fail)

    # ------------------------------------------------------------------ before / after (Pro)
    def compare_with(self, before: dict | None):
        if not require_pro("scene_doctor_ai", self):
            return
        if not before:
            QMessageBox.information(self, "Compare before / after", "First check a render with Scene Check (free) "
                                    "— that becomes the 'before'. Then choose the 'after' render.")
            return
        f, _ = QFileDialog.getOpenFileName(self, "Choose the 'after' render to compare", str(Path.home()),
                                           "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)")
        if not f:
            return
        try:
            after_stats = image_stats(f)
        except Exception as exc:
            return self._fail(f"Couldn't read the image: {exc}")
        after = {"preview": f, "stats": after_stats, "visual": [x.to_dict() for x in preview_findings(after_stats)]}
        self._show_compare(before, after)

    def _show_compare(self, before: dict, after: dict):
        from .fix import CompareSlider
        c = Card(padding=18)
        c.lay.addLayout(card_header("Before and after", "Drag across the image to compare the two renders"))
        if before.get("preview") and Path(before["preview"]).exists():
            cs = CompareSlider()
            cs.setImages(before["preview"], after["preview"])
            c.lay.addWidget(cs)
        g = QGridLayout()
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(8)
        for j, h in enumerate(("", "BEFORE", "AFTER", "")):
            g.addWidget(label(h, "StatLabel"), 0, j)
        rows = compare_image_stats(before["stats"], after["stats"])
        for i, r in enumerate(rows, start=1):
            g.addWidget(label(r["label"], "Muted"), i, 0)
            g.addWidget(label(r["a"]), i, 1)
            g.addWidget(label(r["b"], "H3"), i, 2)
            g.addWidget(Pill(r["verdict"].title(), {"better": C["good"], "worse": C["critical"]}.get(
                r["verdict"], C["text3"])), i, 3)
        g.setColumnStretch(0, 1)
        c.lay.addLayout(g)
        resolved = {x["title"] for x in before.get("visual", [])} - {x["title"] for x in after.get("visual", [])}
        new = {x["title"] for x in after.get("visual", [])} - {x["title"] for x in before.get("visual", [])}
        if resolved:
            c.lay.addWidget(label("Resolved: " + ", ".join(sorted(resolved)), "Muted", wrap=True))
        if new:
            c.lay.addWidget(label("New: " + ", ".join(sorted(new)), "Muted", wrap=True))
        out = answer_view("", 200)
        out.setVisible(False)
        prov = ai.provider()
        abtn = button("Ask the AI what changed", icon_name="sparkle")
        abtn.setEnabled(bool(before.get("preview")) and Path(before["preview"]).exists())

        def ask():
            from ..ai_ui import ensure_ai
            if not ensure_ai(self):
                return
            preview = ai.payload_preview({"before": before["stats"], "after": after["stats"]},
                                         [before["preview"], after["preview"]])
            if not ask_consent(self, "Scene Doctor will ask the AI to compare the two renders.", preview):
                return
            abtn.setEnabled(False)
            abtn.setText("Comparing…")

            def ok(text):
                out.setMarkdown(text)
                out.setVisible(True)
                abtn.setText("Ask the AI what changed")
                abtn.setEnabled(True)

            def bad(msg):
                abtn.setText("Ask the AI what changed")
                abtn.setEnabled(True)
                QMessageBox.warning(self, "Scene Doctor", msg.split("\n")[0])
            def writing(text):
                out.setMarkdown(text)
                out.setVisible(True)
            from ..ai_ui import stream_bg
            self._cmp_worker = stream_bg(lambda: ai.scene_compare(before["stats"], after["stats"], before["preview"],
                                                                  after["preview"]), writing, ok, bad)
        abtn.clicked.connect(ask)
        c.lay.addLayout(hbox(abtn, None))
        if not prov.available():
            c.lay.addWidget(provider_status())
        c.lay.addWidget(out)
        self.doctor_out.addWidget(c)
