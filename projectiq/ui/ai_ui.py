"""Shared UI for AI features: consent before sending, provider status, Markdown answer view."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QLineEdit, QPlainTextEdit, QTextBrowser,
                               QVBoxLayout, QWidget)

from ..core import ai
from ..core.db import get_db
from .state import state
from .theme import C
from .widgets import IconLabel, button, hbox, label, run_bg


def ask_consent(parent: QWidget, what: str, preview: str) -> bool:
    """Shows exactly what will be sent and to whom. Returns True if the user agrees."""
    db = get_db()
    if not db.get_setting("ai.ask_before_sending", True):
        return True
    prov = ai.provider()
    dlg = QDialog(parent)
    dlg.setWindowTitle("Send to AI?")
    dlg.setMinimumSize(620, 520)
    v = QVBoxLayout(dlg)
    v.setContentsMargins(22, 20, 22, 18)
    v.setSpacing(10)
    v.addWidget(label("Send this to the AI?", "H2"))
    via = ("ProjectIQ AI (Claude, through ProjectIQ's service)" if prov.key_name == "relay"
           else f"{prov.label} (model {prov.model}) using your connected key")
    v.addWidget(label(f"{what} The data below will be sent to {via}. Nothing else from your PC is sent.",
                      "Muted", wrap=True))
    box = QPlainTextEdit(preview)
    box.setReadOnly(True)
    v.addWidget(box, 1)
    dont = QCheckBox("Don't ask again (you can turn this back on in Settings › AI)")
    v.addWidget(dont)
    bb = QDialogButtonBox()
    send = bb.addButton("Send", QDialogButtonBox.AcceptRole)
    send.setObjectName("Primary")
    bb.addButton("Cancel", QDialogButtonBox.RejectRole)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    v.addWidget(bb)
    ok = dlg.exec() == QDialog.Accepted
    if ok and dont.isChecked():
        db.set_setting("ai.ask_before_sending", False)
    return ok


def provider_status() -> QWidget:
    """One-line status: which AI is configured, or how to set it up."""
    prov = ai.provider()
    w = QWidget()
    if prov.available():
        txt = "AI: ProjectIQ AI" if prov.key_name == "relay" else f"AI: {prov.label} · {prov.model}"
        l = hbox(IconLabel("good", C["good"], 14), label(txt, "Faint"), None, spacing=6)
    else:
        l = hbox(IconLabel("info", C["warning"], 14), label(prov.unavailable_reason(), "Faint", wrap=True), None,
                 spacing=6)
    w.setLayout(l)
    return w


def open_ai_settings():
    state.navigate.emit("settings")
    from PySide6.QtWidgets import QApplication
    for w in QApplication.topLevelWidgets():
        pages = getattr(w, "pages", None)
        if pages and "settings" in pages:
            pages["settings"].show_section("ai")


def answer_view(markdown: str = "", min_height: int = 300) -> QTextBrowser:
    tb = QTextBrowser()
    tb.setOpenExternalLinks(True)
    tb.setMinimumHeight(min_height)
    tb.setStyleSheet(f"QTextBrowser{{background:transparent;border:none;color:{C['text']};font-size:13px;}}")
    if markdown:
        tb.setMarkdown(markdown)
    tb.setTextInteractionFlags(Qt.TextBrowserInteraction)
    return tb


def _explain(parent: QWidget | None) -> None:
    """AI isn't available: say why, without ever asking for a key."""
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.information(parent, "ProjectIQ AI", ai.not_connected_text())


def ensure_ai(parent: QWidget | None) -> bool:
    """True when AI is ready; otherwise explains why (no key is ever asked for)."""
    if ai.provider().available():
        return True
    _explain(parent)
    return False


def run_ai(parent: QWidget, fn, on_ok, on_err) -> None:
    """Runs an AI call in the background. If AI isn't available, reports why (no key is ever asked for)
    instead of showing an error."""
    prov = ai.provider()
    if not prov.available():
        on_err(prov.unavailable_reason())
        return
    run_bg(lambda progress=None, cancel=None: fn(), on_ok, on_err)
