"""Advanced AI Analysis (Pro): hardware-prioritised plan, predicted slowdowns, render settings for this PC and an
AI deep analysis that explains why the bottlenecks happen. Exports a professional report."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtWidgets import QComboBox, QFrame, QGridLayout, QMessageBox, QVBoxLayout, QWidget

from ...core import ai
from ...core.db import get_db
from ...core.licensing import get_license
from ...core.predict import predict_slowdowns, prioritise, render_recommendations
from ..ai_ui import answer_view, ask_consent, provider_status
from ..motion import ThinkingDrops, burst, stagger_in
from ..paywall import require_pro
from ..state import state
from ..theme import APP_COLORS, C
from ..widgets import (Card, HealthRing, IconLabel, Pill, ProLockedCard, button, card_header, clear_layout, hbox,
                       label, level_pill, page_scaffold, SubNav, run_bg, vbox)

RISK_COLORS = {"High": "critical", "Medium": "warning", "Low": "good"}


class AIAnalysisPage(QWidget):
    def __init__(self):
        super().__init__()
        self.report = None
        self.report_id = None
        self.worker = None
        outer, self.body, right = page_scaffold(
            "AI Analysis", "Deep, hardware-aware analysis: what limits this project on your PC, why, and what to do "
            "first", pro=True, switch=SubNav([("ai_analysis", "Project analysis"), ("doctor", "Scene Doctor")], "ai_analysis"))
        self.picker = QComboBox()
        self.picker.setMinimumWidth(320)
        self.picker.activated.connect(lambda i: self.picker.itemData(i) and self.load(self.picker.itemData(i)))
        right.layout().addWidget(self.picker)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.content = vbox(spacing=16)
        self.body.addLayout(self.content)
        self.body.addStretch(1)
        state.reports_changed.connect(self._fill)
        state.license_changed.connect(self._on_license)
        self._fill()
        self._empty()

    # ------------------------------------------------------------------ data

    def _on_license(self):
        if self.report_id:
            self.load(self.report_id)
        else:
            self._empty()
    def _fill(self):
        self.picker.blockSignals(True)
        self.picker.clear()
        self.picker.addItem("Choose an analysed project…", None)
        rows = get_db().query(
            "SELECT r.id, p.name, r.health FROM reports r JOIN projects p ON p.id=r.project_id JOIN (SELECT project_id, "
            "MAX(created_at) m FROM reports WHERE kind='analysis' GROUP BY project_id) x ON x.project_id=r.project_id "
            "AND x.m=r.created_at ORDER BY r.created_at DESC")
        for r in rows:
            self.picker.addItem(f"{r['name']}  ·  health {r['health']}", r["id"])
            if r["id"] == self.report_id:
                self.picker.setCurrentIndex(self.picker.count() - 1)
        self.picker.blockSignals(False)

    def on_show(self):
        self._fill()
        if self.report_id is None and self.picker.count() > 1:
            self.picker.setCurrentIndex(1)
            self.load(self.picker.itemData(1))

    def _locked(self) -> bool:
        if get_license().has("ai_analysis"):
            return False
        clear_layout(self.content)
        self.content.addWidget(ProLockedCard(
            "Advanced AI Analysis", "Turns the technical report into a clear, prioritised plan for your hardware.",
            ["Deep AI analysis of Blender, Resolve and After Effects projects",
             "Explains why each bottleneck happens, not just that it exists",
             "Recommendations ranked for your CPU, GPU, VRAM, RAM and storage",
             "Predicts where renders, playback and exports will slow down",
             "Professional project health reports (PDF or HTML)"],
            lambda: require_pro("ai_analysis", self)))
        return True

    def _empty(self):
        if self._locked():
            return
        clear_layout(self.content)
        c = Card(padding=28)
        c.add(label("Choose a project", "H2"),
              label("AI Analysis works on an analysed project. Analyse a .blend, .drp, .aep or .aepx file first.",
                    "Muted", wrap=True),
              hbox(button("Analyse a project", "Primary", "analyse", on_click=lambda: state.navigate.emit("analyse")),
                   None))
        self.content.addWidget(c)

    def load(self, rid: int | None):
        if not rid:
            return self._empty()
        data = get_db().report_data(rid)
        if not data:
            return
        self.report, self.report_id = data, rid
        self._fill()
        if self._locked():
            return
        clear_layout(self.content)
        cards = [self._header(), self._priorities(), self._predictions()]
        recs = render_recommendations(data)
        if recs:
            cards.append(self._render_recs(recs))
        cards.append(self._ai_card())
        for c in cards:
            self.content.addWidget(c)
        stagger_in(cards)

    # ------------------------------------------------------------------ sections
    def _header(self) -> Card:
        r = self.report
        c = Card(padding=18)
        ring = HealthRing(64, 6)
        ring.setHealth(r["health"])
        name = Path(r["path"].replace("resolve://", "")).name
        b = r.get("bottleneck") or {}
        acts = hbox(button("Export professional report", "Primary", "download", on_click=self.export),
                    button("Open in Smart Optimizer", icon_name="bolt", on_click=self._to_optimizer), spacing=8)
        c.lay.addLayout(hbox(ring, vbox(hbox(IconLabel(r["app"], APP_COLORS.get(r["app"]), 16), label(name, "H2"),
                                             None, spacing=8),
                                        label(f"Primary limiter: {_limiter(b.get('primary'))} · "
                                              f"cost {b.get('cost_level', '—')}", "Muted"), spacing=3),
                             None, acts, spacing=14))
        return c

    def _priorities(self) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(card_header("Do these first", "Ranked for this project on this PC: severity × how much it "
                                                       "matters for your hardware"))
        items = prioritise(self.report)
        if not items:
            c.lay.addWidget(label("Nothing to fix — this project is in good shape for your hardware.", "Muted"))
        for i, p in enumerate(items, start=1):
            f = p["finding"]
            row = QFrame()
            row.setObjectName("Inset")
            l = hbox(label(str(i), "StatValue"),
                     vbox(hbox(label(f["title"], "H3"), None, level_pill(p["level"]), spacing=8),
                          label(f["detail"], "Muted", wrap=True),
                          label("Why first: " + p["why_first"], "Faint", wrap=True),
                          label("What to do: " + (f.get("recommendation") or "—"), wrap=True), spacing=3),
                     spacing=14, margins=(14, 12, 14, 12))
            row.setLayout(l)
            c.lay.addWidget(row)
        return c

    def _predictions(self) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(card_header("Predicted slowdowns", "Where you'll feel it, based on the project and your "
                                                            "hardware"))
        g = QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)
        for j, h in enumerate(("AREA", "RISK", "WHEN YOU'LL NOTICE", "WHY", "BASIS")):
            g.addWidget(label(h, "StatLabel"), 0, j)
        for i, p in enumerate(predict_slowdowns(self.report), start=1):
            g.addWidget(label(p["area"], "H3"), i, 0)
            g.addWidget(Pill(p["risk"], C[RISK_COLORS[p["risk"]]]), i, 1)
            g.addWidget(label(p["when"], "Muted", wrap=True), i, 2)
            g.addWidget(label(p["why"], "Faint", wrap=True), i, 3)
            g.addWidget(Pill("Measured" if p["basis"] == "measured" else "Estimate",
                             C["info"] if p["basis"] == "measured" else C["text3"], filled=False), i, 4)
        g.setColumnStretch(2, 2)
        g.setColumnStretch(3, 3)
        c.lay.addLayout(g)
        return c

    def _render_recs(self, recs: list[dict]) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(card_header("Render settings for this PC", "Advanced recommendations; apply the supported "
                                                                    "ones in Smart Optimizer"))
        g = QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(8)
        for j, h in enumerate(("SETTING", "CURRENT", "RECOMMENDED", "WHY")):
            g.addWidget(label(h, "StatLabel"), 0, j)
        for i, x in enumerate(recs, start=1):
            g.addWidget(label(x["setting"], "H3"), i, 0)
            g.addWidget(label(x["current"], "Muted"), i, 1)
            rec = label(x["recommended"], "H3")
            rec.setStyleSheet(f"color:{C['good']}")
            g.addWidget(rec, i, 2)
            g.addWidget(label(x["why"], "Faint", wrap=True), i, 3)
        g.setColumnStretch(3, 1)
        c.lay.addLayout(g)
        return c

    def _ai_card(self) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(card_header("AI deep analysis", "Explains the bottlenecks, the mechanism behind them and a "
                                                         "step-by-step plan"))
        c.lay.addWidget(provider_status())
        self.ai_btn = button("Run AI analysis", "Primary", "sparkle", on_click=self.run_ai)
        self.thinking = ThinkingDrops("The AI is reading your project…")
        self.thinking.setVisible(False)
        c.lay.addLayout(hbox(self.ai_btn, self.thinking, None, spacing=12))
        self.ai_view = answer_view("", 380)
        prev = self._previous()
        self.ai_meta = label("", "Faint")
        if prev and prev.get("source_report") != self.report_id:
            # an answer written for an older analysis of this project could describe a scene that has since changed
            # (e.g. a camera added) — don't show it as if it were current
            self.ai_meta.setText("The project changed since the last AI analysis — run it again for an up-to-date "
                                 "answer.")
            prev = None
        if prev:
            self.ai_view.setMarkdown(prev["ai"])
            self.ai_meta.setText(f"Previous analysis · {time.strftime('%d %b %Y %H:%M', time.localtime(prev['created']))}"
                                 f" · {prev.get('model', '')}")
            self.ai_btn.setText("Run again")
        self.ai_view.setVisible(bool(prev))
        c.lay.addWidget(self.ai_meta)
        c.lay.addWidget(self.ai_view)
        return c

    def _previous(self) -> dict | None:
        row = get_db().one("SELECT data FROM reports WHERE kind='ai_analysis' AND project_id=(SELECT project_id FROM "
                           "reports WHERE id=?) ORDER BY created_at DESC LIMIT 1", (self.report_id,))
        return json.loads(row["data"]) if row else None

    # ------------------------------------------------------------------ actions
    def run_ai(self):
        if self.worker or not self.report or not require_pro("ai_analysis", self):
            return
        problem = ai.validate_project_file(self.report.get("path", ""), self.report.get("app"))
        if problem:
            QMessageBox.information(self, "AI Analysis", problem)
            return
        from ..ai_ui import ensure_ai
        if not ensure_ai(self):
            return
        extras = {"priorities": [{"title": p["finding"]["title"], "level": p["level"], "why_first": p["why_first"]}
                                 for p in prioritise(self.report)],
                  "predicted_slowdowns": predict_slowdowns(self.report),
                  "render_recommendations": render_recommendations(self.report)}
        preview = ai.payload_preview({"report": ai.summarise_for_ai(self.report), **extras})
        if not ask_consent(self, "AI Analysis will ask the AI to explain this project's bottlenecks.", preview):
            return
        self.ai_btn.setEnabled(False)
        self.thinking.setVisible(True)
        report = self.report
        prov = ai.provider()

        def done(res):
            text, _payload = res
            self.worker = None
            self.thinking.setVisible(False)
            self.ai_btn.setEnabled(True)
            self.ai_btn.setText("Run again")
            self.ai_view.setMarkdown(text)
            self.ai_view.setVisible(True)
            db = get_db()
            pid = db.one("SELECT project_id FROM reports WHERE id=?", (self.report_id,))["project_id"]
            db.save_report(pid, {"health": report["health"], "counts": {}, "ai": text, "created": time.time(),
                                 "model": f"{prov.label} · {prov.model}", "source_report": self.report_id},
                           kind="ai_analysis")
            self.ai_meta.setText(f"Just now · {prov.label} · {prov.model}")
            burst(self.ai_view, "AI analysis ready")

        def failed(msg):
            self.worker = None
            self.thinking.setVisible(False)
            self.ai_btn.setEnabled(True)
            QMessageBox.warning(self, "AI Analysis", msg.split("\n")[0])
        def writing(text):
            self.ai_view.setMarkdown(text)
            self.ai_view.setVisible(True)
        from ..ai_ui import stream_bg
        self.worker = stream_bg(lambda: ai.deep_analysis(report, extras), writing, done, failed)

    def export(self):
        if not self.report:
            return
        from ..report_export import export_report
        prev = self._previous()
        export_report(self, self.report, prev["ai"] if prev and prev.get("source_report") == self.report_id else None)

    def _to_optimizer(self):
        state.navigate.emit("optimizer")
        page = self.window().pages.get("optimizer")
        if page is not None and self.report_id:
            page.load(self.report_id)


def _limiter(primary: str | None) -> str:
    return {"vram": "GPU memory", "ram": "system memory", "compute": "processing power", "decode": "media decoding",
            "effects": "effects processing", "storage": "storage speed"}.get(primary or "", "nothing dominant")

