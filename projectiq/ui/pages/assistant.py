"""AI Workflow Assistant (Pro): ask about your projects, troubleshoot Blender, Resolve and After Effects, and get
workflow, performance and quality suggestions. Conversations are saved locally."""
from __future__ import annotations

import json
import time

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ...core import ai
from ...core.db import get_db
from ...core.licensing import get_license
from ..ai_ui import ask_consent, provider_status
from ..motion import ThinkingDrops, stagger_in
from ..paywall import require_pro
from ..state import state
from ..theme import C, grad, rgba
from ..widgets import (Card, ProLockedCard, button, card_header, clear_layout, hbox, label, page_scaffold, run_bg,
                       vbox)

SUGGESTIONS = [
    "What should I fix first in this project?",
    "Why is my Blender render slow, and how do I speed it up without losing quality?",
    "How do I set up proxies and Smart Cache in DaVinci Resolve?",
    "How can I make RAM previews faster in After Effects?",
    "My Cycles render says 'Out of GPU memory'. What can I do?",
    "Suggest a better lighting setup for a product shot.",
]


class Bubble(QFrame):
    def __init__(self, role: str, text: str):
        super().__init__()
        self.setObjectName("Inset" if role == "assistant" else "UserBubble")
        if role == "user":
            self.setStyleSheet(f"QFrame#UserBubble{{background:{grad(0.16)};border:1px solid {rgba(C['accent'], 0.35)};"
                               f"border-radius:14px;}}")
        l = QVBoxLayout(self)
        l.setContentsMargins(14, 10, 14, 10)
        l.setSpacing(4)
        who = label("You" if role == "user" else "ProjectIQ Assistant", "StatLabel")
        l.addWidget(who)
        body = QLabel()
        body.setTextFormat(Qt.MarkdownText if role == "assistant" else Qt.PlainText)
        body.setText(text)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        body.setOpenExternalLinks(True)
        l.addWidget(body)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)


class AssistantPage(QWidget):
    def __init__(self):
        super().__init__()
        self.conv_id: int | None = None
        self.messages: list[dict] = []
        self.worker = None
        outer, self.body, right = page_scaffold(
            "Workflow Assistant", "Ask about your projects and get help with Blender, DaVinci Resolve and After Effects",
            pro=True)
        self.new_btn = button("New chat", icon_name="plus", on_click=self.new_chat)
        right.layout().addWidget(self.new_btn)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.content = vbox(spacing=16)
        self.body.addLayout(self.content)
        self.body.addStretch(1)
        self._built_unlocked = None
        state.license_changed.connect(self.on_show)
        state.reports_changed.connect(self._fill_projects)
        self._build()

    # ------------------------------------------------------------------ layout
    def _build(self):
        clear_layout(self.content)
        self._built_unlocked = get_license().has("assistant")
        self._built_ai = ai.provider().available()
        if not self._built_unlocked:
            self.content.addWidget(ProLockedCard(
                "AI Workflow Assistant", "An expert for Blender, Resolve and After Effects that knows your projects.",
                ["Ask questions about your analysed projects",
                 "Troubleshoot Blender, DaVinci Resolve and After Effects problems",
                 "Workflow recommendations with exact menu paths and settings",
                 "Suggestions for performance and visual quality"],
                lambda: require_pro("assistant", self)))
            return
        row = QHBoxLayout()
        row.setSpacing(16)
        # conversations
        side = Card(padding=14)
        side.setFixedWidth(250)
        side.lay.addLayout(card_header("Conversations"))
        self.conv_box = vbox(spacing=4)
        side.lay.addLayout(self.conv_box)
        side.lay.addStretch(1)
        row.addWidget(side)
        # chat
        chat = Card(padding=16)
        self.project = QComboBox()
        self.project.setMinimumWidth(260)
        self._fill_projects()
        chat.lay.addLayout(hbox(label("Project context", "StatLabel"), self.project, None, provider_status(),
                                spacing=10))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setMinimumHeight(380)
        holder = QWidget()
        self.msgs = QVBoxLayout(holder)
        self.msgs.setContentsMargins(2, 2, 8, 2)
        self.msgs.setSpacing(10)
        self.msgs.addStretch(1)
        self.scroll.setWidget(holder)
        chat.lay.addWidget(self.scroll, 1)
        self.thinking = ThinkingDrops("The assistant is thinking…")
        self.thinking.setVisible(False)
        chat.lay.addWidget(self.thinking)
        self.chips = QWidget()
        cl = QVBoxLayout(self.chips)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)
        for i in range(0, len(SUGGESTIONS), 2):
            r = hbox(spacing=6)
            for s in SUGGESTIONS[i:i + 2]:
                b = QPushButton(s)
                b.setObjectName("Chip")
                b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(lambda _=False, t=s: self._ask(t))
                r.addWidget(b)
            r.addStretch(1)
            cl.addLayout(r)
        chat.lay.addWidget(self.chips)
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Ask anything… (Ctrl+Enter to send)")
        self.input.setFixedHeight(76)
        self.input.installEventFilter(self)
        self.send_btn = button("Send", "Primary", "sparkle", on_click=lambda: self._ask(self.input.toPlainText()))
        chat.lay.addLayout(hbox(self.input, self.send_btn, spacing=10))
        row.addWidget(chat, 1)
        self.content.addLayout(row, 1)
        self.send_btn.setEnabled(ai.provider().available())
        self._fill_convs()
        stagger_in([side, chat])

    def eventFilter(self, obj, e):
        if obj is getattr(self, "input", None) and e.type() == QEvent.KeyPress and \
                e.key() in (Qt.Key_Return, Qt.Key_Enter) and e.modifiers() & Qt.ControlModifier:
            self._ask(self.input.toPlainText())
            return True
        return False

    def on_show(self):
        unlocked = get_license().has("assistant")
        if self._built_unlocked != unlocked or (unlocked and self.worker is None and
                                                 getattr(self, "_built_ai", None) != ai.provider().available()):
            self._build()
            if self.conv_id and unlocked:
                self.open_conv(self.conv_id)
        elif unlocked:
            self.send_btn.setEnabled(ai.provider().available() and self.worker is None)
            self._fill_projects()

    def _fill_projects(self):
        if not hasattr(self, "project"):
            return
        try:
            cur = self.project.currentData()
        except RuntimeError:
            return
        self.project.blockSignals(True)
        self.project.clear()
        self.project.addItem("No project (general question)", None)
        rows = get_db().query(
            "SELECT r.id, p.name FROM reports r JOIN projects p ON p.id=r.project_id JOIN (SELECT project_id, "
            "MAX(created_at) m FROM reports WHERE kind='analysis' GROUP BY project_id) x ON x.project_id=r.project_id "
            "AND x.m=r.created_at ORDER BY r.created_at DESC")
        for r in rows:
            self.project.addItem(r["name"], r["id"])
            if r["id"] == cur:
                self.project.setCurrentIndex(self.project.count() - 1)
        self.project.blockSignals(False)

    def _fill_convs(self):
        clear_layout(self.conv_box)
        rows = get_db().query("SELECT id, title, updated_at FROM conversations ORDER BY updated_at DESC LIMIT 40")
        if not rows:
            self.conv_box.addWidget(label("Your conversations are saved here, on this PC.", "Faint", wrap=True))
        for r in rows:
            b = QPushButton(_short(r["title"], 30))
            b.setObjectName("ListItem")
            b.setCheckable(True)
            b.setChecked(r["id"] == self.conv_id)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(time.strftime("%d %b %Y %H:%M", time.localtime(r["updated_at"])))
            b.clicked.connect(lambda _=False, cid=r["id"]: self.open_conv(cid))
            self.conv_box.addWidget(b)

    # ------------------------------------------------------------------ conversation
    def new_chat(self):
        self.conv_id = None
        self.messages = []
        if get_license().has("assistant"):
            self._build()

    def open_conv(self, cid: int):
        row = get_db().one("SELECT * FROM conversations WHERE id=?", (cid,))
        if not row:
            return
        self.conv_id = cid
        self.messages = json.loads(row["messages"])
        if row["project_id"]:
            i = self.project.findData(row["project_id"])
            if i >= 0:
                self.project.setCurrentIndex(i)
        self._render_messages()
        self._fill_convs()

    def _render_messages(self):
        while self.msgs.count() > 1:
            it = self.msgs.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for m in self.messages:
            self._add_bubble(m["role"], m["content"], animate=False)
        self.chips.setVisible(not self.messages)

    def _add_bubble(self, role: str, text: str, animate: bool = True):
        b = Bubble(role, text)
        row = hbox(spacing=0)
        if role == "user":
            row.addStretch(1)
            b.setMaximumWidth(620)
            row.addWidget(b)
        else:
            row.addWidget(b, 1)
        self.msgs.insertLayout(self.msgs.count() - 1, row)
        if animate:
            stagger_in([b])
        QTimer.singleShot(30, lambda: self.scroll.verticalScrollBar().setValue(
            self.scroll.verticalScrollBar().maximum()))

    def _save(self):
        db = get_db()
        now = time.time()
        title = next((m["content"] for m in self.messages if m["role"] == "user"), "Conversation")
        rid = self.project.currentData()
        pid = db.one("SELECT project_id FROM reports WHERE id=?", (rid,))["project_id"] if rid else None
        if self.conv_id is None:
            cur = db.execute("INSERT INTO conversations(created_at, updated_at, title, project_id, messages) "
                             "VALUES(?,?,?,?,?)", (now, now, title[:120], pid, json.dumps(self.messages)))
            self.conv_id = int(cur.lastrowid)
        else:
            db.execute("UPDATE conversations SET updated_at=?, project_id=?, messages=? WHERE id=?",
                       (now, pid, json.dumps(self.messages), self.conv_id))
        self._fill_convs()

    def _ask(self, text: str):
        text = (text or "").strip()
        if not text or self.worker or not require_pro("assistant", self):
            return
        prov = ai.provider()
        if not prov.available():
            QMessageBox.information(self, "Workflow Assistant", prov.unavailable_reason())
            return
        rid = self.project.currentData()
        context = None
        if rid:
            rep = get_db().report_data(rid)
            if rep:
                context = {"selected_project": ai.summarise_for_ai(rep)}
        history = self.messages + [{"role": "user", "content": text}]
        preview = ai.payload_preview({"question": text, "earlier_messages": len(self.messages),
                                      **ai.workspace_context(), **(context or {})})
        if not ask_consent(self, "The assistant will send your question, your PC's specs and the names of your "
                           "analysed projects" + (", plus the selected project's analysis summary." if context
                                                  else "."), preview):
            return
        self.messages = history
        self.input.clear()
        self.chips.setVisible(False)
        self._add_bubble("user", text)
        self._save()
        self.thinking.setVisible(True)
        self.send_btn.setEnabled(False)

        def done(reply):
            self.worker = None
            self.thinking.setVisible(False)
            self.send_btn.setEnabled(True)
            self.messages.append({"role": "assistant", "content": reply})
            self._add_bubble("assistant", reply)
            self._save()

        def failed(msg):
            self.worker = None
            self.thinking.setVisible(False)
            self.send_btn.setEnabled(True)
            QMessageBox.warning(self, "Workflow Assistant", msg.split("\n")[0])
        self.worker = run_bg(lambda progress, cancel: ai.assistant_reply(history, context), done, failed)


def _short(s: str, n: int) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"
