"""Shared UI for AI features: consent before sending, provider status, Markdown answer view."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QLineEdit, QPlainTextEdit, QProgressBar,
                               QTextBrowser, QVBoxLayout, QWidget)

from ..core import ai
from ..core.db import get_db
from .state import state
from .theme import C
from .widgets import IconLabel, button, hbox, label, run_bg


def ask_consent(parent: QWidget, what: str, preview: str) -> bool:
    """ProjectIQ AI runs on this computer, so nothing is sent anywhere and there's nothing to agree to."""
    if ai.provider().key_name == "local":
        return True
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
        txt = "ProjectIQ AI · runs on this computer"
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


def setup_ai(parent: QWidget | None) -> bool:
    """The one-time download of ProjectIQ AI (engine + model), with progress. True when it's ready."""
    from PySide6.QtWidgets import QMessageBox
    from ..core import localai
    if localai.installed():
        return True
    ok, why = localai.supported()
    if not ok:
        QMessageBox.information(parent, "ProjectIQ AI", why)
        return False
    dlg = QDialog(parent)
    dlg.setWindowTitle("ProjectIQ AI")
    dlg.setMinimumWidth(520)
    v = QVBoxLayout(dlg)
    v.setContentsMargins(22, 20, 22, 18)
    v.setSpacing(10)
    v.addWidget(label("Set up ProjectIQ AI", "H2"))
    gb = localai.download_size() / 1e9
    v.addWidget(label(f"ProjectIQ AI runs entirely on this computer — no account, no key, and your projects never "
                      f"leave it. It needs a one-time download of about {gb:.1f} GB. If the download is interrupted, "
                      f"it carries on from where it stopped.", "Muted", wrap=True))
    bar = QProgressBar()
    bar.setRange(0, 1000)
    bar.setVisible(False)
    v.addWidget(bar)
    msg = label("", "Faint", wrap=True)
    v.addWidget(msg)
    bb = QDialogButtonBox()
    go = bb.addButton("Download and set up", QDialogButtonBox.AcceptRole)
    go.setObjectName("Primary")
    later = bb.addButton("Not now", QDialogButtonBox.RejectRole)
    v.addWidget(bb)
    import threading
    stop = threading.Event()                              # set by the dialog's Cancel button
    state_ = {"busy": False}

    def start():
        state_["busy"] = True
        stop.clear()                                      # "Try again" after a cancel starts a fresh attempt
        go.setEnabled(False)
        later.setText("Cancel")
        bar.setVisible(True)
        msg.setText("Downloading…")

        def work(progress=None, cancel=None, **_):         # run_bg passes progress= and cancel=
            localai.install(lambda d, t: progress(int(1000 * d / max(1, t)), f"{d / 1e9:.2f} of {t / 1e9:.1f} GB"),
                            stop)
            return True

        def prog(pct, text=""):
            bar.setValue(int(pct))
            msg.setText(f"Downloading… {text}")

        def done(_):
            state_["busy"] = False
            dlg.accept()

        def failed(err):
            state_["busy"] = False
            go.setEnabled(True)
            go.setText("Try again")
            later.setText("Not now")
            msg.setText(str(err).split("\n")[0])
            import logging
            logging.getLogger("projectiq.ai").error("ProjectIQ AI setup failed: %s", err)
        run_bg(work, done, failed, prog)

    def reject():
        if state_["busy"]:
            stop.set()
            msg.setText("Stopping… the download resumes from here next time.")
            return
        dlg.reject()
    go.clicked.connect(start)
    bb.rejected.connect(reject)
    dlg.exec()
    return localai.installed()


def ensure_ai(parent: QWidget | None) -> bool:
    """True when ProjectIQ AI is ready; otherwise offers its one-time setup (never a key)."""
    if ai.provider().available():
        return True
    return setup_ai(parent)


def stream_bg(fn, on_text, on_ok, on_err):
    """Run an AI call in the background; on_text(text_so_far) is called on the GUI thread while it's written."""
    from ..core import localai

    def work(progress=None, cancel=None):
        with localai.stream_to(lambda t: progress(-1, t)):
            return fn()
    return run_bg(work, on_ok, on_err, (lambda v, m: on_text(m)) if on_text else None)


def run_ai(parent: QWidget, fn, on_ok, on_err, on_text=None) -> None:
    """Runs an AI call in the background. If AI isn't available, reports why (no key is ever asked for)
    instead of showing an error."""
    prov = ai.provider()
    if not prov.available() and not setup_ai(parent):
        on_err(prov.unavailable_reason())
        return
    stream_bg(fn, on_text, on_ok, on_err)
