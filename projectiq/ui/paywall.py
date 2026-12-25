"""The "Get ProjectIQ Pro" pop-up.

Shown whenever someone tries a Pro feature without a Pro plan (the action does not run), and from the Account
page. Pick a plan → secure checkout opens in the browser → the pop-up waits → Pro unlocks by itself the moment the
payment is confirmed. Also offers the one-time 7-day trial and "I have a licence key".
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core import store
from ..core.licensing import PRICES, PRO_FEATURES, TRIAL_DAYS, get_license
from .state import state
from .theme import C, M
from .widgets import IconBadge, IconLabel, button, hbox, label, run_bg, vbox

POLL_MS = 4000
WAIT_LIMIT = 45 * 60
FEATURES = [
    ("palette", "AI Colour Assistant", "The AI designs looks for your frames and writes them into graded copies of "
                                       "your project — Blender, Resolve, After Effects and Unreal"),
    ("analyse", "AI Analysis & Scene Doctor", "Deep AI analysis of any project and an AI critique of your renders"),
    ("bolt", "Smart Optimizer", "Every fix at once with values picked for you, proxies, batch optimising and "
                                "before / after renders"),
    ("sparkle", "AI Enhance", "Let the AI light and grade your Blender scenes"),
    ("clock", "Render Forecast Pro", "Times your whole animation and finds faster settings that look the same"),
    ("film", "Deliver Pro", "Repairs glitched exports, crops to vertical following the subject, converts in batches"),
    ("disk", "Automatic Space Saver", "Weekly cache cleanup and a warning before a drive fills up"),
]


class PlanCard(QFrame):
    def __init__(self, key, name, price, per, note, on_pick):
        super().__init__()
        self.key = key
        self.setObjectName("PlanCard")
        self.setCursor(Qt.PointingHandCursor)
        self._on_pick = on_pick
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(2)
        top = hbox(label(name, "H3"), None, spacing=6)
        if note:
            tag = QLabel(note)
            tag.setObjectName("ProTag")
            top.addWidget(tag)
        v.addLayout(top)
        pl = QLabel(price)
        pl.setStyleSheet("font-size: 26px; font-weight: 700; background: transparent;")
        v.addWidget(pl)
        v.addWidget(label(per, "Faint"))
        self.set_selected(False)

    def set_selected(self, on: bool):
        self.selected = on
        acc = C["accent"]
        self.setStyleSheet(
            f"QFrame#PlanCard{{border-radius:16px;border:{2 if on else 1}px solid "
            f"{acc if on else C['border2']};background:{M['glass_hover'] if on else M['glass']};}}"
            "QFrame#PlanCard QLabel{background:transparent;}")

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._on_pick(self.key)


class PaywallDialog(QDialog):
    def __init__(self, parent=None, feature: str | None = None):
        super().__init__(parent)
        self.setWindowTitle("ProjectIQ Pro")
        self.setModal(True)
        self.setMinimumWidth(640)
        self.plan = "yearly"
        self.waiting_since = 0.0
        self._poll_busy = False
        self.unlocked = False
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 26, 28, 22)
        root.setSpacing(14)
        self.pages = QStackedWidget()
        root.addWidget(self.pages)
        self.pages.addWidget(self._choose_page(feature))
        self.pages.addWidget(self._wait_page())
        self.pages.addWidget(self._done_page())
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self._poll)

    # ------------------------------------------------------------------ page 1: choose
    def _choose_page(self, feature):
        w = QWidget()
        v = vbox(spacing=12)
        w.setLayout(v)
        v.addLayout(hbox(IconBadge("crown", C["accent2"], 44, 22),
                         vbox(label("Unlock ProjectIQ Pro", "H1"),
                              label((f"{PRO_FEATURES.get(feature, 'This')} is part of ProjectIQ Pro."
                                     if feature else "Everything that's free, plus the AI and the power tools."),
                                    "Muted", wrap=True), spacing=2), spacing=14))
        for ic, title, sub in FEATURES:
            v.addLayout(hbox(IconLabel(ic, C["accent"], 17), vbox(label(title, "H3"), label(sub, "Faint", wrap=True),
                                                                 spacing=0), spacing=10))
        row = QHBoxLayout()
        row.setSpacing(10)
        self.cards = []
        for key, name, price, per, note in PRICES:
            c = PlanCard(key, name, price, per, note if key != "yearly" else "Most popular", self._pick)
            self.cards.append(c)
            row.addWidget(c, 1)
        v.addLayout(row)
        self._pick(self.plan)
        self.email = QLineEdit()
        self.email.setPlaceholderText("Email for your receipt (optional)")
        v.addWidget(self.email)
        self.buy = button("Continue to secure checkout", "Primary", "crown", on_click=self.checkout)
        lic = get_license()
        btns = hbox(self.buy, spacing=10)
        if lic.can_start_trial():
            self.trial_btn = button(f"Start {TRIAL_DAYS}-day free trial", icon_name="sparkle",
                                    on_click=self.start_trial)
            btns.addWidget(self.trial_btn)
        btns.addStretch(1)
        btns.addWidget(button("Not now", "Ghost", on_click=self.reject))
        v.addLayout(btns)
        self.msg = label("", "Faint", wrap=True)
        v.addWidget(self.msg)
        # licence key (owner licence, or moving a purchase to a new PC)
        self.key_row = QWidget()
        kl = QHBoxLayout(self.key_row)
        kl.setContentsMargins(0, 0, 0, 0)
        self.key = QLineEdit()
        self.key.setPlaceholderText("Paste your licence key")
        kl.addWidget(self.key, 1)
        kl.addWidget(button("Activate", on_click=self.activate_key))
        self.key_row.setVisible(False)
        link = QPushButton("I already have a licence key")
        link.setFlat(True)
        link.setCursor(Qt.PointingHandCursor)
        link.setStyleSheet(f"QPushButton{{color:{C['accent']};border:none;background:transparent;text-align:left;"
                           "padding:0;font-weight:600;}")
        link.clicked.connect(lambda: (self.key_row.setVisible(True), self.key.setFocus()))
        v.addWidget(link)
        v.addWidget(self.key_row)
        v.addWidget(label("Payments are handled securely by Dodo Payments (cards, UPI, PayPal and more). Cancel a "
                          "subscription any time; Pro stays active until the end of the period you paid for.",
                          "Faint", wrap=True))
        return w

    def _pick(self, key):
        self.plan = key
        for c in self.cards:
            c.set_selected(c.key == key)

    # ------------------------------------------------------------------ page 2: waiting
    def _wait_page(self):
        from .motion import ThinkingDrops
        w = QWidget()
        v = vbox(spacing=14)
        w.setLayout(v)
        v.addWidget(label("Complete your payment", "H1"))
        v.addWidget(label("The secure checkout opened in your browser. ProjectIQ unlocks Pro by itself the moment "
                          "the payment is confirmed — you can keep this window open.", "Muted", wrap=True))
        self.drops = ThinkingDrops("Waiting for payment confirmation…")
        v.addWidget(self.drops)
        self.wait_msg = label("", "Faint", wrap=True)
        v.addWidget(self.wait_msg)
        v.addLayout(hbox(button("Open checkout again", icon_name="external",
                                on_click=lambda: self.url and QDesktopServices.openUrl(QUrl(self.url))),
                         button("I've paid — check now", on_click=lambda: self._poll(manual=True)), None,
                         button("Cancel", "Ghost", on_click=self._stop_waiting), spacing=10))
        self.url = ""
        return w

    # ------------------------------------------------------------------ page 3: done
    def _done_page(self):
        w = QWidget()
        v = vbox(spacing=12)
        w.setLayout(v)
        v.addStretch(1)
        self.done_badge = IconBadge("crown", C["good"], 64, 32)
        v.addWidget(self.done_badge, 0, Qt.AlignHCenter)
        self.done_title = label("Welcome to ProjectIQ Pro", "H1")
        self.done_title.setAlignment(Qt.AlignCenter)
        v.addWidget(self.done_title)
        self.done_sub = label("AI Analysis, Smart Optimizer and the Colour Assistant are unlocked.", "Muted", wrap=True)
        self.done_sub.setAlignment(Qt.AlignCenter)
        v.addWidget(self.done_sub)
        v.addLayout(hbox(None, button("Start using Pro", "Primary", "sparkle", on_click=self.accept), None))
        v.addStretch(1)
        return w

    def _unlocked(self, title: str, sub: str):
        self.unlocked = True
        self.timer.stop()
        get_license_store_clear_pending()
        self.done_title.setText(title)
        self.done_sub.setText(sub)
        self.pages.setCurrentIndex(2)
        state.license_changed.emit()
        from .motion import burst
        QTimer.singleShot(60, lambda: burst(self.done_badge, ""))

    # ------------------------------------------------------------------ actions
    def checkout(self):
        if not store.configured():
            self.msg.setText("Payments aren't set up in this copy of ProjectIQ yet. If you're the owner, follow the "
                             "payment setup guide; otherwise use a licence key.")
            return
        self.buy.setEnabled(False)
        self.msg.setText("Opening secure checkout…")
        email = self.email.text().strip() or None

        def ok(url):
            self.buy.setEnabled(True)
            self.url = url
            from ..core.db import get_db
            get_db().set_setting("store.pending_since", time.time())
            QDesktopServices.openUrl(QUrl(url))
            self.waiting_since = time.time()
            self.pages.setCurrentIndex(1)
            self.timer.start()

        def fail(m):
            self.buy.setEnabled(True)
            self.msg.setText(m.split("\n")[0])
        run_bg(lambda progress=None, cancel=None: store.start_checkout(self.plan, email), ok, fail)

    def _poll(self, manual: bool = False):
        if self._poll_busy:
            return
        if not manual and time.time() - self.waiting_since > WAIT_LIMIT:
            self.timer.stop()
            self.wait_msg.setText("Still waiting? If you paid, ProjectIQ will unlock the next time it starts — or "
                                  "press “I've paid — check now”.")
            return
        self._poll_busy = True

        def done(paid):
            self._poll_busy = False
            if paid:
                self._unlocked("Welcome to ProjectIQ Pro", "Payment confirmed. AI Analysis, Smart Optimizer and "
                                                           "the Colour Assistant are unlocked.")
            elif manual:
                self.wait_msg.setText("Not confirmed yet — payments usually take a few seconds after you finish.")

        def fail(m):
            self._poll_busy = False
            if manual:
                self.wait_msg.setText(m.split("\n")[0])
        run_bg(lambda progress=None, cancel=None: store.check_purchase(), done, fail)

    def _stop_waiting(self):
        self.timer.stop()
        self.pages.setCurrentIndex(0)
        self.msg.setText("If you complete the payment later, Pro unlocks automatically the next time ProjectIQ "
                         "starts.")

    def start_trial(self):
        if get_license().start_trial():
            self._unlocked(f"Your {TRIAL_DAYS}-day Pro trial has started",
                           "Everything in Pro is unlocked for 7 days. You can buy Pro any time from Settings › "
                           "Account.")

    def activate_key(self):
        k = self.key.text().strip()
        if not k:
            return
        ok, text = get_license().activate(k)
        if ok:
            self._unlocked("ProjectIQ Pro is unlocked", text)
            return
        if not store.configured():
            self.msg.setText(text)
            return
        self.msg.setText("Checking your key…")

        def done(_):
            self._unlocked("ProjectIQ Pro is unlocked", "Your purchase is now active on this PC.")
        run_bg(lambda progress=None, cancel=None: store.activate_key(k), done,
               lambda m: self.msg.setText(m.split("\n")[0]))

    def done(self, r):
        self.timer.stop()
        super().done(r)


def get_license_store_clear_pending():
    from ..core.db import get_db
    get_db().set_setting("store.pending_since", None)


def require_pro(feature: str, parent: QWidget | None = None) -> bool:
    """Use before any Pro action: True if allowed; otherwise the paywall opens and the action must not run."""
    if get_license().has(feature):
        return True
    dlg = PaywallDialog(parent.window() if parent is not None else None, feature)
    dlg.exec()
    return get_license().has(feature)
