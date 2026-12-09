"""Fix: choose safe optimisations and generate an optimised COPY (Smart Optimizer)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QMessageBox,
                               QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QHeaderView)

from ...core.apps import detect_apps
from ...core.db import get_db
from ...core.findings import finding_level, fmt_num
from ...core.licensing import get_license
from ...core.optimizer import optimise
from ..paywall import require_pro
from ..nav import switch
from ..state import state
from ..theme import APP_COLORS, C, health_color
from ..motion import LiquidProgress, burst
from ..widgets import (Card, IconBadge, IconLabel, Pill, StatTile, button, card_header, clear_layout, hbox,
                       label, level_pill, page_scaffold, pro_tag, run_bg, vbox)


class CompareSlider(QWidget):
    """Before/after render with a draggable split. Drawn from images scaled once with high-quality filtering at the
    screen's real pixel density, so it looks as sharp as the render itself. Double-click opens the full-size image
    of the side under the cursor."""

    def __init__(self):
        super().__init__()
        self.a: QPixmap | None = None
        self.b: QPixmap | None = None
        self.paths = ("", "")
        self._cache: tuple | None = None
        self.split = 0.5
        self.setMinimumHeight(320)
        self.setCursor(Qt.SplitHCursor)
        self.setToolTip("Drag to compare · double-click to open the full-size render")

    def setImages(self, a: str, b: str):
        self.paths = (a, b)
        self.a, self.b = QPixmap(a), QPixmap(b)
        self._cache = None
        self._fit_height()
        self.update()

    def _fit_height(self):
        if self.a and self.a.width():
            w = max(self.width(), 600)
            self.setMinimumHeight(max(320, min(720, int(w * self.a.height() / self.a.width()))))

    def resizeEvent(self, e):
        self._cache = None
        super().resizeEvent(e)

    def _target(self) -> QRectF:
        sz = self.a.size().scaled(self.size(), Qt.KeepAspectRatio)
        if sz.width() > self.a.width():  # never blow a render up past its own pixels
            sz = self.a.size()
        return QRectF((self.width() - sz.width()) / 2, (self.height() - sz.height()) / 2, sz.width(), sz.height())

    def _scaled(self, r: QRectF):
        dpr = self.devicePixelRatioF()
        key = (int(r.width()), int(r.height()), dpr)
        if self._cache is None or self._cache[0] != key:
            pw, ph = max(1, int(r.width() * dpr)), max(1, int(r.height() * dpr))
            out = []
            for pm in (self.a, self.b):
                same = (pm.width(), pm.height()) == (pw, ph)
                sp = QPixmap(pm) if same else pm.scaled(pw, ph, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                sp.setDevicePixelRatio(dpr)
                out.append(sp)
            self._cache = (key, out[0], out[1])
        return self._cache[1], self._cache[2]

    def mouseMoveEvent(self, e):
        self.split = min(1, max(0, e.position().x() / max(1, self.width())))
        self.update()

    mousePressEvent = mouseMoveEvent

    def mouseDoubleClickEvent(self, e):
        if not self.a or self.a.isNull():
            return
        r = self._target()
        cut = r.left() + r.width() * self.split
        path = self.paths[0] if e.position().x() < cut else self.paths[1]
        if path and os.path.exists(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(C["bg"]))
        if not self.a or self.a.isNull() or not self.b or self.b.isNull():
            return
        r = self._target()
        a, b = self._scaled(r)
        tl = r.topLeft()
        p.drawPixmap(tl, b)
        cut = r.left() + r.width() * self.split
        p.save()
        p.setClipRect(QRectF(r.left(), r.top(), cut - r.left(), r.height()))
        p.drawPixmap(tl, a)
        p.restore()
        p.setPen(QPen(QColor("#FFFFFF"), 2))
        p.drawLine(QPointF(cut, r.top()), QPointF(cut, r.bottom()))
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(cut, r.center().y()), 7, 7)
        for text, rect, align in (("BEFORE", QRectF(r.left() + 10, r.top() + 8, 70, 20), Qt.AlignCenter),
                                  ("AFTER", QRectF(r.right() - 80, r.top() + 8, 70, 20), Qt.AlignCenter)):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 120))
            p.drawRoundedRect(rect, 10, 10)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(rect, align, text)


class FixPage(QWidget):
    """mode "fix": the free workspace, up to two safe fixes per copy.
    mode "optimizer": Smart Optimizer (Pro), several fixes in one copy with before/after renders."""

    def __init__(self, mode: str = "fix"):
        super().__init__()
        self.mode = mode
        self.multi = mode == "optimizer"
        self.worker = None
        self.checks = []
        self.report = None
        self.report_id = None
        self.project_id = None
        if self.multi:
            outer, self.body, right = page_scaffold(
                "Smart Optimizer", "Combine several safe optimisations into one copy, with before-and-after "
                "renders and a visual-difference check", pro=True)
        else:
            outer, self.body, right = page_scaffold(
                "Fix", "Apply up to two safe optimisations at a time to a separate copy. Your original is never modified",
                switch=switch("fix"))
        self.picker = QComboBox()
        self.picker.setMinimumWidth(340)
        self.picker.activated.connect(self._picked)
        right.layout().addWidget(self.picker)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        # safety banner
        banner = Card(padding=14)
        banner.lay.addLayout(hbox(IconBadge("shield", C["good"], 34, 18),
                                  vbox(label("Non-destructive by design", "H3"),
                                       label("Every change is written to Documents › ProjectIQ Optimised, with a "
                                             "change log. Resized textures and proxies are new files. To undo, keep "
                                             "using your original project.", "Faint", wrap=True), spacing=2),
                                  spacing=12))
        self.body.addWidget(banner)
        self.content = vbox(spacing=16)
        self.body.addLayout(self.content)
        self.body.addStretch(1)
        state.open_fix.connect(self.load)
        state.reports_changed.connect(self._fill_picker)
        state.license_changed.connect(self._license_changed)
        self._fill_picker()
        self._empty()

    def _locked(self) -> bool:
        return self.multi and not get_license().has("smart_optimizer")

    def _license_changed(self):
        if self.report_id:
            self.load(self.report_id)
        else:
            self._empty()

    def _show_locked(self) -> bool:
        if not self._locked():
            return False
        from ..widgets import ProLockedCard
        clear_layout(self.content)
        self.content.addWidget(ProLockedCard(
            "Smart Optimizer", "Apply several optimisations in one pass and see exactly what changed.",
            ["Combine texture, geometry and render fixes into one optimised copy",
             "Before-and-after renders with a draggable comparison",
             "Measured visual difference, so you know the look is preserved",
             "Full change log; your original project is never modified"],
            lambda: require_pro("smart_optimizer", self)))
        return True

    @staticmethod
    def _fresh(rid) -> bool:
        """Only a project analysed in this session opens by itself; after a restart the page starts empty."""
        row = get_db().one("SELECT created_at FROM reports WHERE id=?", (rid,)) if rid else None
        return bool(row and row["created_at"] and float(row["created_at"]) >= state.started)

    def on_show(self):
        self._fill_picker()
        if self.report_id is None and self.picker.count() > 1 and self._fresh(self.picker.itemData(1)):
            self.picker.setCurrentIndex(1)
            self._picked(1)

    def _fill_picker(self):
        self.picker.blockSignals(True)
        cur = self.report_id
        self.picker.clear()
        self.picker.addItem("Choose an analysed project…", None)
        rows = get_db().query(
            "SELECT r.id, p.name, p.app, r.health FROM reports r JOIN projects p ON p.id=r.project_id "
            "JOIN (SELECT project_id, MAX(created_at) m FROM reports WHERE kind='analysis' GROUP BY project_id) x "
            "ON x.project_id=r.project_id AND x.m=r.created_at ORDER BY r.created_at DESC")
        for r in rows:
            self.picker.addItem(f"{r['name']}  ·  health {r['health']}", r["id"])
            if r["id"] == cur:
                self.picker.setCurrentIndex(self.picker.count() - 1)
        self.picker.blockSignals(False)

    def _picked(self, idx):
        rid = self.picker.itemData(idx)
        if rid:
            self.load(rid)

    def _empty(self):
        if self._show_locked():
            return
        clear_layout(self.content)
        if self.multi:
            self.content.addWidget(self._batch_card())
        c = Card(padding=28)
        c.add(label("Nothing to optimise yet", "H2"),
              label("Analyse a project first. ProjectIQ will list the safe optimisations it can apply.", "Muted"),
              hbox(button("Analyse a project", "Primary", "analyse", on_click=lambda: state.navigate.emit("analyse")), None))
        self.content.addWidget(c)

    # ------------------------------------------------------------------ selection
    def load(self, rid: int):
        db = get_db()
        data = db.report_data(rid)
        if not data:
            return
        row = db.one("SELECT project_id FROM reports WHERE id=?", (rid,))
        self.report, self.report_id, self.project_id = data, rid, row["project_id"]
        self._fill_picker()
        if self._show_locked():
            return
        clear_layout(self.content)
        fixes = [f for f in data["findings"] if f.get("fix")]
        pro = self.multi
        name = Path(data["path"].replace("resolve://", "")).name

        head = Card(padding=18)
        head.lay.addLayout(hbox(IconLabel(data["app"], APP_COLORS.get(data["app"]), 20),
                                vbox(label(name, "H2"), label(data["path"], "Faint"), spacing=2), None,
                                Pill(f"Health {data['health']}", health_color(data["health"])), spacing=12))
        self.content.addWidget(head)

        if not fixes:
            c = Card(padding=24)
            c.add(label("No automatic fixes needed", "H2"),
                  label("The analysis didn't find anything ProjectIQ can safely change for you. Check Analyse for "
                        "manual recommendations.", "Muted", wrap=True))
            self.content.addWidget(c)
            return

        card = Card(padding=18)
        card.lay.addLayout(card_header(
            "Available optimisations",
            "Each one explains what it preserves. Recommended options are pre-selected." if self.multi else
            "Choose up to two. Each explains what it preserves."))
        self.checks: list[tuple[QCheckBox, dict]] = []
        self.param_getters: dict = {}
        picked_default = 0
        seen = set()
        for f in fixes:
            fx = f["fix"]
            key = (fx["kind"], fx["label"])
            if key in seen:
                continue
            seen.add(key)
            row = QFrame()
            row.setObjectName("Inset")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(14, 12, 14, 12)
            rl.setSpacing(12)
            cb = QCheckBox()
            pro_only = not self.multi and fx["kind"] in PRO_ONLY_KINDS
            if pro_only:
                cb.setEnabled(False)
                cb.setToolTip("Proxy optimisation is part of Smart Optimizer Pro.")
            elif self.multi:
                cb.setChecked(bool(fx.get("default")))
            elif fx.get("default") and picked_default < FREE_MAX_FIXES:
                cb.setChecked(True)
                picked_default += 1
            cb.toggled.connect(lambda on, c=cb: self._toggled(c, on))
            rl.addWidget(cb, 0, Qt.AlignTop)
            head = hbox(label(fx["label"], "H3"), None, level_pill(finding_level(f)), spacing=8)
            if pro_only:
                head.insertWidget(1, pro_tag())
            col = vbox(head, label(f["title"] + " — " + f["detail"], "Faint", wrap=True),
                       hbox(IconLabel("shield", C["good"], 13),
                            label("Preserves: " + fx.get("preserves", ""), "Faint", wrap=True), spacing=6),
                       spacing=4)
            if self.multi:
                editor, getter = param_editors(fx)
                if editor is not None:
                    col.addWidget(editor)
                    self.param_getters[id(fx)] = getter
            rl.addLayout(col, 1)
            card.lay.addWidget(row)
            self.checks.append((cb, fx))
        if not any(cb.isChecked() for cb, _ in self.checks):   # nothing recommended: pre-pick the first usable one
            first = next((cb for cb, _ in self.checks if cb.isEnabled()), None)
            if first is not None:
                first.setChecked(True)
        self._pick_order = [cb for cb, _ in self.checks if cb.isChecked()]
        self.content.addWidget(card)

        opts = Card(padding=18)
        if self.multi:
            opts.lay.addLayout(card_header("Optimised copy", "All selected fixes are applied to one new copy"))
        else:
            opts.lay.addLayout(card_header("Apply fix", "The fix is written to a new copy of your project"))
        if data["app"] == "blender":
            opts.lay.addLayout(hbox(IconLabel("shield", C["good"], 15), label(
                "Look guard: ProjectIQ renders the original and the copy and compares them. Any change that alters "
                "how your scene looks is left out automatically.", "Faint", wrap=True), spacing=8))
        if not pro:
            opts.lay.addLayout(hbox(IconLabel("bolt", C["accent2"], 15),
                                    label("Want three or more fixes at once, your own settings and batch optimising? "
                                          "Use Smart Optimizer.", "Faint", wrap=True), None,
                                    button("Open Smart Optimizer", on_click=self._to_optimizer), spacing=8))
        if data["app"] == "blender" and not detect_apps()["blender"]["installed"]:
            opts.lay.addWidget(label("Blender wasn't found — set its location in Settings › Connected apps.",
                                     "Faint"))
        self.run_btn = button("Create optimised copy", "Primary", "bolt", on_click=self.run)
        self.prog = LiquidProgress()
        self.prog.setVisible(False)
        self.prog_lbl = label("", "Muted")
        opts.lay.addLayout(hbox(self.run_btn, None))
        opts.lay.addWidget(self.prog)
        opts.lay.addWidget(self.prog_lbl)
        self.content.addWidget(opts)
        if self.multi:
            from ...core.predict import render_recommendations
            recs = render_recommendations(data)
            if recs:
                self.content.addWidget(_render_recs_card(recs))
        self.result_box = vbox(spacing=16)
        self.content.addLayout(self.result_box)
        self._show_history()
        if self.multi:
            self.content.addWidget(self._batch_card())
        self._update_run()

    # ------------------------------------------------------------------ batch (Pro)
    def _batch_card(self) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(card_header("Batch optimisation", "Apply each project's recommended fixes to new copies, "
                                                          "one project after another"))
        allowed = get_license().has("batch_optimise")
        rows = get_db().query(
            "SELECT r.id, r.project_id, p.name, p.app, r.health FROM reports r JOIN projects p ON p.id=r.project_id "
            "JOIN (SELECT project_id, MAX(created_at) m FROM reports WHERE kind='analysis' GROUP BY project_id) x "
            "ON x.project_id=r.project_id AND x.m=r.created_at ORDER BY p.name")
        self.batch_checks = []
        if not rows:
            c.lay.addWidget(label("Analyse a few projects first; they'll be listed here.", "Faint"))
        for r in rows:
            cb = QCheckBox(f"{r['name']}   ·   {r['app'].title()}   ·   health {r['health']}")
            cb.setEnabled(allowed)
            c.lay.addWidget(cb)
            self.batch_checks.append((cb, r["project_id"], r["id"]))
        self.batch_btn = button("Optimise selected projects", "Primary", "bolt", on_click=self._run_batch)
        self.batch_btn.setEnabled(allowed and bool(rows))
        self.batch_prog = LiquidProgress()
        self.batch_prog.setVisible(False)
        self.batch_lbl = label("", "Muted", wrap=True)
        c.lay.addLayout(hbox(self.batch_btn, None))
        if not allowed:
            c.lay.addLayout(hbox(pro_tag(), label("Batch optimisation is part of ProjectIQ Pro.", "Faint"), None,
                                 spacing=8))
        c.lay.addWidget(self.batch_prog)
        c.lay.addWidget(self.batch_lbl)
        self.batch_results = vbox(spacing=6)
        c.lay.addLayout(self.batch_results)
        return c

    def _run_batch(self):
        if self.worker or not require_pro("batch_optimise", self):
            return
        items = [(pid, rid) for cb, pid, rid in self.batch_checks if cb.isChecked()]
        if not items:
            self.batch_lbl.setText("Tick at least one project.")
            return
        from ...core.optimizer import batch_optimise
        self.batch_btn.setEnabled(False)
        self.batch_prog.setVisible(True)
        self.batch_prog.setValue(0)
        clear_layout(self.batch_results)

        def prog(v, m):
            self.batch_prog.setValue(v)
            self.batch_lbl.setText(m)

        def done(results):
            self.worker = None
            self.batch_btn.setEnabled(True)
            self.batch_prog.setVisible(False)
            ok = sum(1 for r in results if r["ok"] and not r.get("skipped"))
            self.batch_lbl.setText(f"Finished: {ok} optimised copy(ies) created. Originals were not modified.")
            for r in results:
                if r.get("error"):
                    txt, col = f"Failed: {r['error']}", C["critical"]
                elif r.get("skipped"):
                    txt, col = r.get("note", "Skipped"), C["text3"]
                else:
                    hb, ha = r.get("before_health"), r.get("after_health")
                    txt = f"{r['changes']} change(s)" + (f" · health {hb} → {ha}" if ha is not None else "")
                    col = C["good"]
                self.batch_results.addLayout(hbox(label(r["project"], "H3"), None, Pill(txt, col), spacing=8))
            state.reports_changed.emit()
            if ok:
                burst(self.batch_btn, f"{ok} project(s) optimised")

        def failed(msg):
            self.worker = None
            self.batch_btn.setEnabled(True)
            self.batch_prog.setVisible(False)
            self.batch_lbl.setText(msg.split("\n")[0])
        self.worker = run_bg(batch_optimise, done, failed, prog, items)

    def _to_optimizer(self):
        state.navigate.emit("optimizer")
        page = self.window().pages.get("optimizer")
        if page is not None and self.report_id:
            page.load(self.report_id)

    def _toggled(self, cb, on: bool):
        if not self.multi:          # Fix applies up to two optimisations: a third tick replaces the oldest
            order = getattr(self, "_pick_order", [])
            order = [c for c in order if c is not cb and c.isChecked()]
            if on:
                order.append(cb)
            while len(order) > FREE_MAX_FIXES:
                oldest = order.pop(0)
                oldest.blockSignals(True)
                oldest.setChecked(False)
                oldest.blockSignals(False)
            self._pick_order = order
        self._update_run()

    def _update_run(self):
        sel = [fx for cb, fx in self.checks if cb.isChecked()]
        ok = bool(sel) and (self.multi or len(sel) <= FREE_MAX_FIXES) and self.worker is None
        self.run_btn.setEnabled(ok)
        if not sel:
            self.prog_lbl.setText("Select one or two optimisations." if not self.multi else
                                  "Select at least one optimisation.")
        else:
            n = len(sel)
            self.prog_lbl.setText(f"{n} optimisation{'s' if n != 1 else ''} selected" +
                                  ("." if self.multi or n < FREE_MAX_FIXES else
                                   " (the most the free Fix applies at once)."))

    # ------------------------------------------------------------------ run
    def selected_fixes(self) -> list[dict]:
        """Checked fixes, with any parameters the user adjusted in Smart Optimizer applied."""
        out = []
        for cb, fx in self.checks:
            if not cb.isChecked():
                continue
            fx2 = dict(fx)
            getter = self.param_getters.get(id(fx)) if self.multi else None
            if getter:
                fx2["params"] = {**(fx.get("params") or {}), **getter()}
            out.append(fx2)
        return out

    def run(self):
        sel = self.selected_fixes()
        if not sel or (not self.multi and len(sel) > FREE_MAX_FIXES):
            return
        if self.multi and not require_pro("smart_optimizer", self):
            return
        self.run_btn.setEnabled(False)
        self.prog.setVisible(True)
        self.prog.setValue(0)
        self.worker = run_bg(optimise, self._done, self._failed, self._progress,
                             self.project_id, self.report_id, self.report, sel)

    def _progress(self, v, m):
        self.prog.setValue(v)
        if m:
            self.prog_lbl.setText(m)

    def _failed(self, msg):
        self.worker = None
        self.prog.setVisible(False)
        self._update_run()
        if msg.strip() != "Cancelled.":
            import logging
            logging.error("Optimisation failed: %s", msg)
            box = QMessageBox(QMessageBox.Warning, "Optimisation couldn't finish",
                              msg.split("\n\n")[0] + "\n\nYour original project is unchanged.", parent=self)
            box.setDetailedText(msg)
            box.exec()

    def _done(self, res: dict):
        self.worker = None
        self.prog.setVisible(False)
        self._update_run()
        self.prog_lbl.setText("Done. Your original project was not modified.")
        state.reports_changed.emit()
        state.toast.emit("Optimised copy created", "good")
        state.notify.emit("Optimisation complete", Path(res.get("output", "")).name)
        self._show_result(res)
        burst(self.run_btn, "Optimised copy created")

    def _show_result(self, res: dict):
        clear_layout(self.result_box)
        c = Card(padding=18)
        c.lay.addLayout(card_header("Before and after", res.get("output", "")))
        tiles = hbox(spacing=12)
        if res.get("after_health") is not None:
            tiles.addWidget(StatTile("Health", f"{res['before_health']} → {res['after_health']}", "",
                                     "shield", health_color(res["after_health"])))
        if res.get("after_memory_gb") is not None and res.get("before_memory_gb"):
            pct = (1 - res["after_memory_gb"] / res["before_memory_gb"]) * 100
            tiles.addWidget(StatTile("Est. GPU memory", f"{res['before_memory_gb']:.1f} → {res['after_memory_gb']:.1f} GB",
                                     f"{pct:+.0f}% saved" if pct > 0 else "", "memory"))
        if res.get("after_tris") is not None:
            tiles.addWidget(StatTile("Triangles", f"{fmt_num(res['before_tris'])} → {fmt_num(res['after_tris'])}", "",
                                     "cube"))
        if res.get("visual"):
            sim = res["visual"]["similarity"] * 100
            tiles.addWidget(StatTile("Visual match", f"{sim:.1f}%", f"{res['visual']['changed_pixels'] * 100:.1f}% of "
                                     "pixels noticeably changed", "compare",
                                     C["good"] if sim > 97 else C["warning"]))
        if tiles.count():
            c.lay.addLayout(tiles)
        lc = res.get("look_check")
        if lc:
            if lc["status"] == "passed":
                txt, col, ic = "Look check passed — the copy renders the same as your original.", C["good"], "good"
            elif lc["status"] == "changed":
                txt, col, ic = ("The copy still looks slightly different. Compare the previews before using it.",
                                C["warning"], "alert")
            else:
                txt, col, ic = (lc.get("note") or "The look couldn't be checked.", C["text2"], "info")
            if lc.get("removed"):
                txt += " Left out to keep your look: " + ", ".join(lc["removed"]) + "."
            c.lay.addLayout(hbox(IconLabel(ic, col, 16), label(txt, wrap=True), spacing=8))
        if res.get("before_png") and res.get("after_png"):
            cs = CompareSlider()
            cs.setImages(res["before_png"], res["after_png"])
            c.lay.addWidget(label("Drag across the image to compare", "Faint"))
            c.lay.addWidget(cs)
        tbl = QTableWidget(len(res.get("changes", [])), 4)
        tbl.setHorizontalHeaderLabels(["Change", "Target", "Before", "After"])
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        tbl.setWordWrap(True)
        for i, ch in enumerate(res.get("changes", [])):
            vals = [ch.get("action", "").replace("_", " "), ch.get("target", ""), ch.get("before", ""),
                    ch.get("after", "") + (f"  ⚠ {ch['error']}" if ch.get("error") else "")]
            for j, v in enumerate(vals):
                tbl.setItem(i, j, QTableWidgetItem(str(v)))
        tbl.resizeRowsToContents()
        tbl.setMinimumHeight(min(420, 44 + 40 * max(1, len(res.get("changes", [])))))
        c.lay.addWidget(tbl)
        folder = res.get("folder")
        out = res.get("output", "")
        acts = hbox(button("Save copy to…", "Primary", "download", on_click=lambda: self._save_copy(folder)),
                    button("Show in folder", icon_name="folder", on_click=lambda: _open(folder)), spacing=8)
        if out.endswith(".blend") and detect_apps()["blender"]["installed"]:
            acts.addWidget(button("Open in Blender", icon_name="blender",
                                  on_click=lambda: subprocess.Popen([detect_apps()["blender"]["path"], out])))
        acts.addWidget(button("View change log", icon_name="file",
                              on_click=lambda: _open(str(Path(folder) / "ProjectIQ changes.html"))))
        if out.endswith(".blend"):
            acts.addWidget(button("Analyse optimised copy", icon_name="analyse",
                                  on_click=lambda: state.analyse_path.emit(out)))
        acts.addStretch(1)
        c.lay.addLayout(acts)
        self.result_box.addWidget(c)

    def _save_copy(self, folder: str | None):
        """Copy the optimised project (and its folder: textures, proxies, change log) wherever the user wants."""
        if not folder or not os.path.isdir(folder):
            QMessageBox.information(self, "Save copy", "The optimised copy is no longer there.")
            return
        dest = QFileDialog.getExistingDirectory(self, "Save the optimised copy to…", str(Path.home() / "Documents"))
        if not dest:
            return
        import shutil
        target = Path(dest) / (Path(self.report["path"].replace("resolve://", "")).stem + " (optimised)")
        n = 2
        while target.exists():
            target = Path(dest) / (Path(self.report["path"].replace("resolve://", "")).stem + f" (optimised {n})")
            n += 1
        try:
            shutil.copytree(folder, target)
        except OSError as exc:
            QMessageBox.warning(self, "Save copy", f"Couldn't save the copy there:\n{exc}")
            return
        state.toast.emit(f"Saved to {target}", "good")
        _open(str(target))

    def _show_history(self):
        rows = get_db().query("SELECT * FROM optimisations WHERE project_id=? ORDER BY created_at DESC LIMIT 5",
                              (self.project_id,))
        if not rows:
            return
        c = Card(padding=18)
        c.lay.addLayout(card_header("Previous optimised copies"))
        from ..widgets import ago
        for r in rows:
            out = r["output_path"]
            c.lay.addLayout(hbox(IconLabel("copy", C["text3"], 16),
                                 vbox(label(Path(out).name, "H3"), label(f"{ago(r['created_at'])} · "
                                                                         f"{len(__import__('json').loads(r['changes']))} changes",
                                                                         "Faint"), spacing=1), None,
                                 button("Open", "Ghost", "external",
                                        on_click=lambda _=False, o=out: _open(o if os.path.isdir(o) else str(Path(o).parent))),
                                 spacing=10))
        self.result_box.addWidget(c)


def _open(path: str | None):
    if path and os.path.exists(path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))


# ------------------------------------------------------------------ Smart Optimizer Pro controls
from ...core.optimizer import FREE_MAX_FIXES, PRO_ONLY_KINDS  # noqa: E402  (proxies and 3+ fixes are Pro)


def param_editors(fx: dict):
    """Inline controls for a fix's parameters. Returns (widget or None, getter returning the edited params)."""
    kind = fx["kind"]
    p = fx.get("params") or {}
    w = QWidget()
    l = QHBoxLayout(w)
    l.setContentsMargins(0, 4, 0, 0)
    l.setSpacing(8)
    getters = {}

    def combo(key, text, options, current):
        cb = QComboBox()
        for lab, val in options:
            cb.addItem(lab, val)
        i = cb.findData(current)
        cb.setCurrentIndex(i if i >= 0 else 0)
        l.addWidget(label(text, "Faint"))
        l.addWidget(cb)
        getters[key] = cb.currentData

    def spin(key, text, lo, hi, current, step=1, decimals=0):
        sb = QDoubleSpinBox() if decimals else QSpinBox()
        if decimals:
            sb.setDecimals(decimals)
        sb.setRange(lo, hi)
        sb.setSingleStep(step)
        sb.setValue(current)
        l.addWidget(label(text, "Faint"))
        l.addWidget(sb)
        getters[key] = sb.value

    if kind == "downscale_textures":
        combo("max_size", "Max texture size", [("1024 px", 1024), ("2048 px", 2048), ("4096 px", 4096),
                                                ("8192 px", 8192)], int(p.get("max_size", 2048)))
    elif kind == "cap_subdivision":
        spin("render_max", "Render level ≤", 0, 6, int(p.get("render_max", 3)))
        spin("viewport_max", "Viewport level ≤", 0, 6, int(p.get("viewport_max", 2)))
    elif kind == "decimate":
        spin("ratio", "Keep", 0.05, 0.95, float(p.get("ratio", 0.5)), 0.05, 2)
        l.addWidget(label("of the triangles", "Faint"))
    elif kind == "render_settings":
        if "samples" in p:
            spin("samples", "Samples", 16, 16384, int(p["samples"]), 64)
        if "max_bounces" in p:
            spin("max_bounces", "Max bounces", 1, 128, int(p["max_bounces"]))
        if "volume_bounces" in p:
            spin("volume_bounces", "Volume bounces", 0, 32, int(p["volume_bounces"]))
    elif kind == "volume_step":
        spin("step_rate", "Volume step rate", 0.5, 16.0, float(p.get("step_rate", 2.0)), 0.5, 1)
    elif kind == "make_proxies":
        combo("codec", "Codec", [("ProRes Proxy", "prores_proxy"), ("DNxHR LB", "dnxhr_lb")],
              p.get("codec", "prores_proxy"))
        combo("max_height", "Height", [("540p", 540), ("720p", 720), ("1080p", 1080)], int(p.get("max_height", 1080)))
    if not getters:
        return None, None
    l.addStretch(1)
    return w, (lambda: {k: g() for k, g in getters.items()})


def _render_recs_card(recs: list[dict]) -> Card:
    c = Card(padding=18)
    c.lay.addLayout(card_header("Advanced render-setting recommendations",
                                "For this scene on this PC. Settings ProjectIQ can change are in the list above."))
    g = QGridLayout()
    g.setHorizontalSpacing(14)
    g.setVerticalSpacing(8)
    for j, h in enumerate(("SETTING", "CURRENT", "RECOMMENDED", "WHY", "")):
        g.addWidget(label(h, "StatLabel"), 0, j)
    for i, x in enumerate(recs, start=1):
        g.addWidget(label(x["setting"], "H3"), i, 0)
        g.addWidget(label(x["current"], "Muted"), i, 1)
        rec = label(x["recommended"], "H3")
        rec.setStyleSheet(f"color:{C['good']}")
        g.addWidget(rec, i, 2)
        g.addWidget(label(x["why"], "Faint", wrap=True), i, 3)
        g.addWidget(Pill("Automatic" if x.get("fix") else "Manual", C["info"] if x.get("fix") else C["text3"],
                         filled=False), i, 4)
    g.setColumnStretch(3, 1)
    c.lay.addLayout(g)
    return c
