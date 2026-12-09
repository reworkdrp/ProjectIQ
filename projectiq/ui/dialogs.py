"""ProjectIQ's own message boxes: the same floating glass cards as the rest of the app (tinted icon badge, clear
title, readable text, rounded pill buttons) instead of Windows' grey boxes with warning triangles.

install() swaps QMessageBox.information / warning / critical / question for these, so every existing call in the
app gets the new look with the same arguments and return values.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from . import theme
from .theme import C

SHADOW = 18
SB = QMessageBox.StandardButton
KINDS = {"info": ("info", "accent"), "warning": ("alert", "warning"), "critical": ("critical", "critical"),
         "question": ("help", "accent"), "good": ("good", "good")}
TEXTS = {SB.Ok: "OK", SB.Yes: "Yes", SB.No: "No", SB.Cancel: "Cancel", SB.Save: "Save", SB.Discard: "Discard",
         SB.Close: "Close", SB.Retry: "Try again", SB.Ignore: "Ignore", SB.Abort: "Stop", SB.Open: "Open",
         SB.Apply: "Apply", SB.YesToAll: "Yes to all", SB.NoToAll: "No to all", SB.Reset: "Reset",
         SB.RestoreDefaults: "Restore defaults", SB.Help: "Help", SB.SaveAll: "Save all"}
AFFIRM = (SB.Ok, SB.Yes, SB.Save, SB.Open, SB.Apply, SB.Retry, SB.YesToAll, SB.SaveAll)
NEGATIVE = (SB.Cancel, SB.No, SB.Close, SB.Abort, SB.Discard, SB.NoToAll, SB.Ignore)


class GlassDialog(QDialog):
    def __init__(self, parent: QWidget | None, kind: str, title: str, text: str, buttons, default=SB.NoButton):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle(title or "ProjectIQ")
        self.result_button = SB.NoButton
        icon_name, color_key = KINDS.get(kind, KINDS["info"])
        self.color = QColor(C.get(color_key) or C["accent"])
        self.setMinimumWidth(440)
        self.setMaximumWidth(560)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW + 22, SHADOW + 20, SHADOW + 22, SHADOW + 18)
        outer.setSpacing(14)
        from .widgets import IconBadge
        head = QHBoxLayout()
        head.setSpacing(14)
        head.addWidget(IconBadge(icon_name, self.color.name(), 42, 21), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(6)
        t = QLabel(title or "ProjectIQ")
        t.setWordWrap(True)
        t.setStyleSheet(f"background:transparent;color:{C['text']};font-size:16px;font-weight:700;")
        col.addWidget(t)
        body = QLabel(text or "")
        body.setWordWrap(True)
        body.setTextFormat(Qt.PlainText if "<" not in (text or "") else Qt.AutoText)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        body.setOpenExternalLinks(True)
        body.setStyleSheet(f"background:transparent;color:{C['text2']};font-size:13px;")
        col.addWidget(body)
        head.addLayout(col, 1)
        outer.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        order = [b for b in TEXTS if buttons & b]
        order.sort(key=lambda b: (b in AFFIRM, ))            # negative first, the main action last (right)
        if not order:
            order = [SB.Ok]
        main = default if default in order else next((b for b in reversed(order) if b in AFFIRM), order[-1])
        self._escape = next((b for b in order if b in NEGATIVE), main if len(order) == 1 else order[0])
        for b in order:
            btn = QPushButton(TEXTS[b])
            btn.setCursor(Qt.PointingHandCursor)
            btn.setMinimumWidth(92)
            primary = b == main
            fg = "#FFFFFF" if primary else C["text"]
            bg = self.color.name() if primary else theme.M.get("btn", C["surface2"])
            hover = self.color.lighter(112).name() if primary else theme.M.get("btn_hover", C["surface3"])
            edge = "transparent" if primary else theme.M.get("btn_edge", C["border"])
            btn.setStyleSheet(f"QPushButton{{background:{bg};color:{fg};border:1px solid {edge};border-radius:12px;"
                              f"padding:8px 18px;font-weight:600;font-size:13px;}}"
                              f"QPushButton:hover{{background:{hover};}}")
            btn.clicked.connect(lambda _=False, sb=b: self._done(sb))
            if primary:
                btn.setDefault(True)
                btn.setAutoDefault(True)
                QTimer.singleShot(0, btn.setFocus)
            row.addWidget(btn)
        outer.addLayout(row)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=lambda: self._done(self._escape))
        self._fx = QGraphicsOpacityEffect(self)
        self._fx.setOpacity(0.0)
        self.setGraphicsEffect(self._fx)
        self._drag: QPoint | None = None

    def _done(self, sb):
        self.result_button = sb
        self.accept() if sb in AFFIRM else self.reject()

    def showEvent(self, e):
        super().showEvent(e)
        par = self.parentWidget()
        host = par.window() if par is not None else None
        geo = host.frameGeometry() if host is not None and host.isVisible() else \
            QApplication.primaryScreen().availableGeometry()
        self.adjustSize()
        target = geo.center() - QPoint(self.width() // 2, self.height() // 2)
        a = QPropertyAnimation(self._fx, b"opacity", self)
        a.setDuration(160)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        m = QPropertyAnimation(self, b"pos", self)
        m.setDuration(220)
        m.setEasingCurve(QEasingCurve.OutCubic)
        m.setStartValue(target + QPoint(0, 14))
        m.setEndValue(target)
        a.start(QPropertyAnimation.DeleteWhenStopped)
        m.start(QPropertyAnimation.DeleteWhenStopped)

    # drag the card around by its body
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        dark = theme.MODE == "dark"
        r = QRectF(SHADOW, SHADOW, self.width() - 2 * SHADOW, self.height() - 2 * SHADOW)
        rad = 20.0
        for i in range(SHADOW, 0, -2):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(10, 10, 24, int(4 + (SHADOW - i) * (1.4 if dark else 0.9))))
            p.drawRoundedRect(r.adjusted(-i * 0.6, -i * 0.4 + 4, i * 0.6, i * 0.6 + 4), rad + i * 0.5, rad + i * 0.5)
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        p.setClipPath(path)
        g = QLinearGradient(r.topLeft(), r.bottomLeft())
        if dark:
            g.setColorAt(0, QColor(40, 40, 50, 250))
            g.setColorAt(1, QColor(28, 28, 36, 250))
        else:
            g.setColorAt(0, QColor(255, 255, 255, 252))
            g.setColorAt(1, QColor(246, 247, 251, 250))
        p.fillRect(r, g)
        tint = QLinearGradient(r.left(), r.top(), r.left() + r.width() * 0.7, r.top() + r.height())
        c = QColor(self.color)
        c.setAlpha(40 if dark else 26)
        tint.setColorAt(0, c)
        c.setAlpha(0)
        tint.setColorAt(1, c)
        p.fillRect(r, tint)
        sheen = QLinearGradient(r.topLeft(), r.topLeft() + QPoint(0, 30))
        sheen.setColorAt(0, QColor(255, 255, 255, 50 if dark else 140))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(r.left(), r.top(), r.width(), 30), sheen)
        accent = QRectF(r.left(), r.top(), 4, r.height())
        p.fillRect(accent, self.color)
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 46 if dark else 200), 1))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), rad, rad)


current: GlassDialog | None = None          # the dialog on screen (tests press its buttons)


def _show(kind, parent, title, text, buttons, default) -> SB:
    global current
    dlg = GlassDialog(parent, kind, title, text, buttons, default)
    current = dlg
    try:
        dlg.exec()
    finally:
        current = None
    res = dlg.result_button if dlg.result_button != SB.NoButton else dlg._escape
    dlg.deleteLater()
    return res


def information(parent, title, text, buttons=SB.Ok, defaultButton=SB.NoButton):
    return _show("info", parent, title, text, buttons, defaultButton)


def warning(parent, title, text, buttons=SB.Ok, defaultButton=SB.NoButton):
    return _show("warning", parent, title, text, buttons, defaultButton)


def critical(parent, title, text, buttons=SB.Ok, defaultButton=SB.NoButton):
    return _show("critical", parent, title, text, buttons, defaultButton)


def question(parent, title, text, buttons=SB.Yes | SB.No, defaultButton=SB.NoButton):
    return _show("question", parent, title, text, buttons, defaultButton)


_orig = {}


def install() -> None:
    """Every QMessageBox.information / warning / critical / question in the app now shows a ProjectIQ card."""
    if _orig:
        return
    for name, fn in (("information", information), ("warning", warning), ("critical", critical),
                     ("question", question)):
        _orig[name] = getattr(QMessageBox, name)
        setattr(QMessageBox, name, staticmethod(fn))
