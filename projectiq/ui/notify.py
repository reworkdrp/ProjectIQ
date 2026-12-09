"""Statistic pop-ups: glass notification cards stacked bottom-right, and the background monitor that feeds
them from the live work-session tracker. When ProjectIQ isn't the active window the same notice goes to the
Windows notification area instead, so it reaches you while you work in Blender, Resolve or After Effects."""
from __future__ import annotations

import logging

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, QRectF, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core import activity
from ..core.db import get_db
from . import icons
from .state import state
from .theme import APP_COLORS, C, SEV_COLORS

SHADOW = 12          # px of soft shadow drawn around each card
CARD_W = 380
DISMISS_MS = 9000
LEVEL_ICON = {"good": "good", "warning": "alert", "critical": "critical", "info": "clock"}


def _motion() -> bool:
    try:
        from .motion import motion_enabled
        return motion_enabled()
    except Exception:
        return True


class NotificationCard(QWidget):
    """One glass pop-up: app badge, title, statistics, optional action, close button and a draining
    liquid timer line along the bottom. Hovering pauses the timer."""
    closed = Signal(object)
    action = Signal(str, object)  # action id, notice

    def __init__(self, parent: QWidget, n: activity.Notice):
        super().__init__(parent)
        self.n = n
        self.color = QColor(SEV_COLORS.get(n.level) if n.level in ("warning", "critical")
                            else APP_COLORS.get(n.app, C["accent"]))
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setFixedWidth(CARD_W + 2 * SHADOW)
        self._left = 1.0
        self._closing = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SHADOW + 14, SHADOW + 12, SHADOW + 10, SHADOW + 14)
        lay.setSpacing(12)
        from .widgets import IconBadge
        badge = IconBadge(n.app if n.app in APP_COLORS else LEVEL_ICON.get(n.level, "bell"), self.color.name(), 36, 19)
        lay.addWidget(badge, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel(n.title)
        title.setObjectName("NoticeTitle")
        title.setWordWrap(True)
        title.setStyleSheet(f"background:transparent;color:{C['text']};font-weight:700;font-size:13px;")
        top.addWidget(title, 1)
        x = QPushButton()
        x.setObjectName("NoticeClose")
        x.setIcon(icons.icon("x", C["text3"], C["text"]))
        x.setIconSize(icons.qsize(12))
        x.setFixedSize(22, 22)
        x.setCursor(Qt.PointingHandCursor)
        x.setToolTip("Dismiss")
        x.setStyleSheet("QPushButton{background:transparent;border:none;border-radius:11px;}"
                        f"QPushButton:hover{{background:{C['surface3']};}}")
        x.clicked.connect(self.dismiss)
        top.addWidget(x, 0, Qt.AlignTop)
        col.addLayout(top)
        body = QLabel(n.body)
        body.setWordWrap(True)
        body.setStyleSheet(f"background:transparent;color:{C['text2']};font-size:12px;line-height:140%;")
        col.addWidget(body)
        acts = QHBoxLayout()
        acts.setSpacing(8)
        acts.setContentsMargins(0, 6, 0, 0)
        labels = {"analyse": "Analyse now", "activity": "View activity"}
        if n.action in labels and (n.action != "analyse" or n.path):
            b = QPushButton(labels[n.action])
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(f"QPushButton{{background:{self.color.name()};color:white;border:none;border-radius:9px;"
                            f"padding:4px 12px;font-weight:600;font-size:12px;}}"
                            f"QPushButton:hover{{background:{self.color.lighter(112).name()};}}")
            b.clicked.connect(lambda: (self.action.emit(n.action, n), self.dismiss()))
            acts.addWidget(b)
            acts.addStretch(1)
            col.addLayout(acts)
        lay.addLayout(col, 1)

        self.opacity = QGraphicsOpacityEffect(self)
        self.opacity.setOpacity(0.0)
        self.setGraphicsEffect(self.opacity)
        self.timer = QVariantAnimation(self)
        self.timer.setStartValue(1.0)
        self.timer.setEndValue(0.0)
        self.timer.setDuration(DISMISS_MS + (2500 if n.level in ("warning", "critical") else 0))
        self.timer.valueChanged.connect(self._tick)
        self.timer.finished.connect(self.dismiss)
        self.adjustSize()

    # ------------------------------------------------------------------ motion
    def appear(self, pos: QPoint):
        self.move(pos + QPoint(60 if _motion() else 0, 0))
        self.show()
        self.raise_()
        if _motion():
            a = QPropertyAnimation(self, b"pos", self)
            a.setDuration(420)
            a.setEasingCurve(QEasingCurve.OutBack)
            a.setStartValue(self.pos())
            a.setEndValue(pos)
            a.start(QPropertyAnimation.DeleteWhenStopped)
            f = QPropertyAnimation(self.opacity, b"opacity", self)
            f.setDuration(260)
            f.setStartValue(0.0)
            f.setEndValue(1.0)
            f.start(QPropertyAnimation.DeleteWhenStopped)
        else:
            self.move(pos)
            self.opacity.setOpacity(1.0)
        self.timer.start()

    def glide_to(self, pos: QPoint):
        if not _motion():
            self.move(pos)
            return
        a = QPropertyAnimation(self, b"pos", self)
        a.setDuration(300)
        a.setEasingCurve(QEasingCurve.OutCubic)
        a.setStartValue(self.pos())
        a.setEndValue(pos)
        a.start(QPropertyAnimation.DeleteWhenStopped)

    def dismiss(self):
        if self._closing:
            return
        self._closing = True
        self.timer.stop()
        if not _motion() or not self.isVisible():
            self.closed.emit(self)
            self.deleteLater()
            return
        f = QPropertyAnimation(self.opacity, b"opacity", self)
        f.setDuration(220)
        f.setStartValue(self.opacity.opacity())
        f.setEndValue(0.0)
        a = QPropertyAnimation(self, b"pos", self)
        a.setDuration(240)
        a.setEasingCurve(QEasingCurve.InCubic)
        a.setStartValue(self.pos())
        a.setEndValue(self.pos() + QPoint(70, 0))
        f.finished.connect(lambda: (self.closed.emit(self), self.deleteLater()))
        a.start(QPropertyAnimation.DeleteWhenStopped)
        f.start(QPropertyAnimation.DeleteWhenStopped)

    def _tick(self, v):
        self._left = float(v)
        self.update()

    def enterEvent(self, e):
        if self.timer.state() == QVariantAnimation.Running:
            self.timer.pause()
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self.timer.state() == QVariantAnimation.Paused:
            self.timer.resume()
        super().leaveEvent(e)

    # ------------------------------------------------------------------ 3D glass body
    def paintEvent(self, _):
        from . import theme
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(SHADOW, SHADOW, self.width() - 2 * SHADOW, self.height() - 2 * SHADOW)
        rad = 18.0
        dark = theme.MODE == "dark"
        # soft layered shadow, a little lower than the card so it floats
        for i in range(SHADOW, 0, -2):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(20, 18, 40, int(5 + (SHADOW - i) * (1.6 if dark else 1.1))))
            p.drawRoundedRect(r.adjusted(-i * 0.55, -i * 0.35 + 3, i * 0.55, i * 0.55 + 3), rad + i * 0.5, rad + i * 0.5)
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p.setClipPath(path)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        if dark:
            g.setColorAt(0, QColor(46, 44, 66, 236))
            g.setColorAt(1, QColor(28, 27, 42, 236))
        else:
            g.setColorAt(0, QColor(255, 255, 255, 238))
            g.setColorAt(1, QColor(246, 247, 252, 228))
        p.fillRect(r, g)
        # tinted glow from the left edge in the app / level colour
        tint = QLinearGradient(r.left(), 0, r.left() + r.width() * 0.6, 0)
        c = QColor(self.color)
        c.setAlpha(46 if dark else 34)
        tint.setColorAt(0, c)
        c.setAlpha(0)
        tint.setColorAt(1, c)
        p.fillRect(r, tint)
        # top sheen (the "3D" lip of the glass)
        sheen = QLinearGradient(r.topLeft(), r.topLeft() + QPoint(0, 26))
        sheen.setColorAt(0, QColor(255, 255, 255, 70 if dark else 150))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(r.left(), r.top(), r.width(), 26), sheen)
        # draining liquid timer line
        if self._left > 0:
            bar = QRectF(r.left(), r.bottom() - 3, r.width() * self._left, 3)
            bg = QLinearGradient(bar.topLeft(), bar.topRight())
            c1, c2 = QColor(self.color), QColor(self.color).lighter(140)
            bg.setColorAt(0, c1)
            bg.setColorAt(1, c2)
            p.fillRect(bar, bg)
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 60 if dark else 210), 1))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rad, rad)
        p.setPen(QPen(QColor(0, 0, 0, 40 if dark else 22), 1))
        p.drawRoundedRect(r.adjusted(-0.5, -0.5, 0.5, 0.5), rad + 0.5, rad + 0.5)


class NotificationStack(QObject):
    """Keeps pop-ups stacked bottom-right over the window content; newest at the bottom."""
    MAX = 4

    def __init__(self, host: QWidget):
        super().__init__(host)
        self.host = host
        self.cards: list[NotificationCard] = []
        host.installEventFilter(self)

    def push(self, n: activity.Notice, on_action=None) -> NotificationCard:
        card = NotificationCard(self.host, n)
        card.closed.connect(self._removed)
        if on_action:
            card.action.connect(on_action)
        while len([c for c in self.cards if not c._closing]) >= self.MAX:
            next(c for c in self.cards if not c._closing).dismiss()
        self.cards.append(card)
        card.appear(self._slot(card, len(self.cards) - 1))
        self._reflow(skip=card)
        return card

    def _slot(self, card, index) -> QPoint:
        y = self.host.height() - 14
        for c in reversed(self.cards[index:]):
            y -= c.height() - 2 * SHADOW + 10
        y -= SHADOW
        return QPoint(self.host.width() - card.width() - 14 + SHADOW, y)

    def _reflow(self, skip=None):
        for i, c in enumerate(self.cards):
            if c is not skip:
                c.glide_to(self._slot(c, i))

    def _removed(self, card):
        if card in self.cards:
            self.cards.remove(card)
        self._reflow()

    def eventFilter(self, obj, e):
        if obj is self.host and e.type() == QEvent.Resize:
            for i, c in enumerate(self.cards):
                c.move(self._slot(c, i))
        return False


class ActivityMonitor(QObject):
    """Polls for open projects in the background and turns the tracker's notices into pop-ups."""
    notice = Signal(object)
    updated = Signal()

    def __init__(self, parent=None, tracker=None):
        super().__init__(parent)
        # a tracker handed over from the previous window (instant light/dark switch) keeps live sessions running
        self.tracker = tracker or activity.ActivityTracker(get_db())
        self.snapshot: dict = {"items": []}
        self._busy = False
        self.timer = QTimer(self)
        self.timer.setInterval(activity.POLL_SECONDS * 1000)
        self.timer.timeout.connect(self.poll)
        self.apply_settings()

    def apply_settings(self):
        on = bool(activity.setting(get_db(), "activity.tracking"))
        if on and not self.timer.isActive():
            self.timer.start()
            QTimer.singleShot(2500, self.poll)
        elif not on and self.timer.isActive():
            self.timer.stop()
            self.tracker.stop()
            self.snapshot = {"items": []}
            self.updated.emit()

    def poll(self):
        if self._busy or not self.timer.isActive():
            return
        self._busy = True
        from .widgets import run_bg

        def fail(msg):
            self._busy = False
            logging.warning("activity scan failed: %s", msg)
        run_bg(lambda progress=None, cancel=None: activity.scan_open_projects(), self._apply, fail)

    def _apply(self, snap):
        self._busy = False
        try:                                     # node setups saved from inside Blender join the library
            from ..core import nodelib
            if nodelib.import_inbox():
                state.nodes_changed.emit()
        except Exception:
            pass
        if not self.timer.isActive():
            return
        self.feed(snap)

    def feed(self, snap: dict, now: float | None = None) -> list:
        """Run one snapshot through the tracker (also used by tests)."""
        self.snapshot = snap
        out = self.tracker.poll(snap, now)
        db = get_db()
        for n in out:
            activity.save_notice(db, n)
            self.notice.emit(n)
        self.updated.emit()
        if out:
            state.activity_changed.emit()
        self._backup(self.tracker.drain_backups())
        return out

    def _backup(self, paths: list[str]):
        """Auto version backups, copied on a background thread so a big project never freezes the window."""
        from ..core import versions
        if not paths or not versions.enabled():
            return
        from .widgets import run_bg

        def job(progress=None, cancel=None):
            return [p for p in paths if versions.snapshot(p)]

        def done(made):
            if made:
                state.versions_changed.emit()
        run_bg(job, done, lambda msg: logging.warning("version backup failed: %s", msg))

    def stop(self):
        self.timer.stop()
        self.tracker.stop()
