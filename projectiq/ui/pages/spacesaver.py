"""Space Saver: what the creative apps' caches take up, per drive and per app, and a safe way to get it back."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QCheckBox, QFileDialog, QMessageBox, QSpinBox, QVBoxLayout, QWidget

from ...core import spacesaver as S
from ...core.findings import fmt_bytes
from ..paywall import require_pro
from ..state import state
from ..theme import APP_COLORS, C
from ..widgets import (Card, IconBadge, button, clear_layout, hbox, label, page_scaffold, pro_tag, run_bg, vbox)


def _ago(t: float | None) -> str:
    if not t:
        return "never used"
    d = time.time() - t
    if d < 86400:
        return "used today"
    if d < 86400 * 45:
        return f"used {int(d // 86400)} days ago"
    if d < 86400 * 365:
        return f"used {int(d // (86400 * 30))} months ago"
    return f"used {d / (86400 * 365):.1f} years ago"


class DriveBar(QWidget):
    """A drive's space: what's used, what the caches on it take, and what's free."""

    def __init__(self, d: dict, cache_bytes: int):
        super().__init__()
        self.d, self.cache = d, cache_bytes
        self.setFixedHeight(10)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        t = max(1, self.d["total"])
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["surface3"]))
        p.drawRoundedRect(r, 5, 5)
        used = self.d["used"] / t
        p.setBrush(QColor(C["critical"] if self.d["free"] / t < 0.08 else C["text3"]))
        p.drawRoundedRect(QRectF(0, 0, r.width() * used, r.height()), 5, 5)
        c = min(used, self.cache / t)
        if c > 0:
            p.setBrush(QColor(C["accent"]))
            p.drawRoundedRect(QRectF(r.width() * (used - c), 0, max(4.0, r.width() * c), r.height()), 5, 5)
        p.end()


class ItemRow(QWidget):
    def __init__(self, page: "SpaceSaverPage", it: dict):
        super().__init__()
        self.it = it
        self.box = QCheckBox()
        self.box.setChecked(it["id"] in page.selected)
        self.box.toggled.connect(lambda on: page.toggle(it["id"], on))
        title = label(it["title"], "H3")
        where = label(it["where"], "Faint")
        where.setToolTip(it["where"])
        where.setMinimumWidth(80)
        bits = [_ago(it["last_used"])]
        if it.get("project"):
            bits.insert(0, os.path.basename(it["project"]))
        note = label(" · ".join(bits) + ("" if it["safe"] else "  ·  not rebuilt automatically"), "Faint")
        if not it["safe"]:
            note.setStyleSheet(f"color:{C['warning']};")
        self.setToolTip(it["note"])
        size = label(fmt_bytes(it["size"]), "H3")
        lay = hbox(self.box, vbox(title, where, note, spacing=1), None, size, spacing=12)
        lay.setContentsMargins(0, 6, 0, 6)
        self.setLayout(lay)


class SpaceSaverPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold(
            "Space Saver", "The caches your creative apps leave behind, and a safe way to get the space back. "
                           "Your projects and renders are never touched.")
        self.scan_btn = button("Scan", None, "refresh", on_click=self.scan)
        right.layout().addWidget(self.scan_btn)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.result: dict | None = None
        self.selected: set[str] = set()
        self._busy = False
        self.header = Card(padding=20, spacing=12)
        body.addWidget(self.header)
        self.groups_host = QWidget()
        self.groups = QVBoxLayout(self.groups_host)
        self.groups.setContentsMargins(0, 0, 0, 0)
        self.groups.setSpacing(14)
        body.addWidget(self.groups_host)
        self.auto = Card(padding=18, spacing=10)
        body.addWidget(self.auto)
        self.where = Card(padding=18, spacing=8)
        body.addWidget(self.where)
        body.addStretch(1)
        self._render()

    # ------------------------------------------------------------------ lifecycle
    def on_show(self):
        if self.result is None and not self._busy:
            QTimer.singleShot(150, self.scan)
        else:
            self._render()

    # ------------------------------------------------------------------ scanning / cleaning
    def scan(self):
        if self._busy:
            return
        self._busy = True
        self._status = "Looking for caches…"
        self._render()

        def prog(v, msg):
            self._status = msg
            self._header()

        def done(res):
            self._busy = False
            self.result = res
            self.selected = {i["id"] for i in res["items"] if i["safe"]}
            self._render()

        def fail(msg):
            self._busy = False
            self._status = "The scan stopped: " + str(msg).split("\n")[0]
            self._render()
        run_bg(lambda progress=None, cancel=None: S.scan(progress, cancel), done, fail, prog)

    def toggle(self, iid: str, on: bool):
        (self.selected.add if on else self.selected.discard)(iid)
        self._header()

    def _chosen(self) -> list[dict]:
        return [i for i in (self.result or {}).get("items", []) if i["id"] in self.selected]

    def clean(self):
        items = self._chosen()
        if not items or self._busy:
            return
        total = sum(i["size"] for i in items)
        risky = [i for i in items if not i["safe"]]
        msg = (f"Delete {len(items)} cache{'s' if len(items) != 1 else ''} and free {fmt_bytes(total)}?\n\n"
               "The apps rebuild these when they need them. Your project files and renders are not touched.")
        if risky:
            msg += (f"\n\n{len(risky)} of them (backup copies or proxies) are not rebuilt automatically.")
        if QMessageBox.question(self, "Free up space", msg) != QMessageBox.Yes:
            return
        states = S.app_states()
        end = [a for a in dict.fromkeys(i["app"] for i in items) if states.get(a, {}).get("state") == "left over"]
        if end:
            names = " and ".join(S.APP_NAMES[a] for a in end)
            many = len(end) > 1
            if QMessageBox.question(self, "Left running in the background", f"{names} {'are' if many else 'is'} closed, but part of "
                                    f"{'them' if many else 'it'} is still running with no window and may be holding the cache.\n\nEnd "
                                    f"{'those' if many else 'it'} and clear the cache?") != QMessageBox.Yes:
                end = []
        self._busy = True
        self._status = "Clearing…"
        self._render()

        def prog(v, m):
            self._status = m
            self._header()

        def done(res):
            self._busy = False
            gone = set(res["cleaned"])
            ring = getattr(self, "ring", None)
            try:
                left = {i["id"] for i in self.result["items"]} - gone
                hit = [k for k, i in enumerate(getattr(self, "_ring_ids", [])) if i in gone]
                if len(ring.items) > len(self._ring_ids) and not (left - set(self._ring_ids)):
                    hit.append(len(self._ring_ids))               # the "more" part went too
                show = ring.burst(hit)
            except (AttributeError, RuntimeError):
                show = False
            self.result["items"] = [i for i in self.result["items"] if i["id"] not in gone]
            self.result["safe_bytes"] = sum(i["size"] for i in self.result["items"] if i["safe"])
            self.selected -= gone
            QTimer.singleShot(1150, self._render) if show else self._render()
            text = f"Freed {fmt_bytes(res['freed'])}"
            if res["skipped"]:
                text += f" · {len(res['skipped'])} skipped"
                by: dict[str, list] = {}                         # one line per reason, with what it's about
                for title, size, why in res["left"]:
                    by.setdefault(why, []).append((title, size))
                lines = []
                for why, its in list(by.items())[:8]:
                    lines.append(f"• {why}.\n   {', '.join(dict.fromkeys(t for t, _s in its))} ({fmt_bytes(sum(x for _t, x in its))})")
                QMessageBox.information(self, "Some caches were skipped", "\n".join(lines))
            state.toast.emit(text, "good")

        def fail(m):
            self._busy = False
            self._status = "Clearing stopped: " + str(m).split("\n")[0]
            self._render()
        
        def job(progress=None, cancel=None):
            if end:
                progress(1, "Ending what was left running…")
                S.end_leftovers(end)
            return S.clean(items, progress, cancel)
        run_bg(job, done, fail, prog)

    # ------------------------------------------------------------------ drawing
    def _render(self):
        self._header()
        self._groups()
        self._auto()
        self._where()

    def _header(self):
        clear_layout(self.header.lay)
        res = self.result
        chosen = self._chosen()
        if self._busy and not res:
            self.header.lay.addWidget(label("Scanning…", "H2"))
            self.header.lay.addWidget(label(getattr(self, "_status", ""), "Faint"))
            return
        if res is None:
            self.header.lay.addWidget(label("Find out what your apps' caches are taking up", "H2"))
            self.header.lay.addWidget(label(getattr(self, "_status", "") or "Scanning starts automatically.",
                                            "Faint"))
            return
        n = len(res["items"])
        if not n:
            big, sub = "All clear", "No caches worth clearing were found in the folders ProjectIQ looked in."
        else:
            apps = sorted({S.APP_NAMES[i["app"]] for i in res["items"]})
            big = fmt_bytes(res["safe_bytes"])
            sub = (f"can be freed safely — found in {n} place{'s' if n != 1 else ''} across " + ", ".join(apps))
        from ..theme import DISPLAY, display_px
        host = self.header.lay
        left = vbox(spacing=8)
        row = QHBoxLayout()
        row.setSpacing(24)
        row.addLayout(left, 1)
        host.addLayout(row)
        if n:                                                  # what's taking the space, as a ring to turn
            from ..fx import warm
            from ..scene3d import Ring
            items = sorted(res["items"], key=lambda i: -i["size"])
            lt, mid, dp = warm()
            self._ring_ids = [i["id"] for i in items[:7]]
            top = [(i["title"], i["size"], fmt_bytes(i["size"])) for i in items[:7]]
            rest = sum(i["size"] for i in items[7:])
            if rest:
                top.append((f"{len(items) - 7} more", rest, fmt_bytes(rest)))
            k = max(1, len(top) - 1)
            cols = [QColor(int(lt.red() + (dp.red() - lt.red()) * i / k), int(lt.green() + (dp.green() - lt.green()) * i / k),
                           int(lt.blue() + (dp.blue() - lt.blue()) * i / k)).name() for i in range(len(top))]
            self.ring = Ring([(*t, c) for t, c in zip(top, cols)], (fmt_bytes(sum(i["size"] for i in items)), "in caches"), 300)
            self.ring.setMinimumWidth(360)
            row.addWidget(self.ring, 1)
        num = label(big)
        num.setStyleSheet(f"font-family:'{DISPLAY}'; font-size:{display_px(50)}px; font-weight:300; letter-spacing:-1px; color:{C['accent']};")
        left.addWidget(num)
        left.addWidget(label(sub, "Muted", wrap=True))
        # drives, with the caches on each shown in the accent colour
        drives = sorted(S.drives(), key=lambda d: -len(d["mount"]))
        claimed: dict[str, int] = {}
        for i in res["items"]:
            for d in drives:
                if os.path.normcase(i["paths"][0]).startswith(os.path.normcase(d["mount"])):
                    claimed[d["mount"]] = claimed.get(d["mount"], 0) + i["size"]
                    break
        for d in sorted(drives, key=lambda d: d["mount"]):
            cache = claimed.get(d["mount"], 0)
            txt = f"{fmt_bytes(d['free'])} free of {fmt_bytes(d['total'])}"
            if cache:
                txt += f"  ·  caches {fmt_bytes(cache)}"
            left.addLayout(hbox(label(d["mount"], "H3"), None, label(txt, "Faint"), spacing=8))
            left.addWidget(DriveBar(d, cache))
        st = S.settings()
        acts = hbox(spacing=10)
        size = sum(i["size"] for i in chosen)
        b = button(f"Free {fmt_bytes(size)}" if chosen else "Choose what to clear", "Primary", "trash",
                   on_click=self.clean)
        b.setEnabled(bool(chosen) and not self._busy)
        acts.addWidget(b)
        if self._busy:
            acts.addWidget(label(getattr(self, "_status", ""), "Faint"))
        acts.addStretch(1)
        if st["freed_total"] > 0:
            acts.addWidget(label(f"ProjectIQ has freed {fmt_bytes(st['freed_total'])} so far", "Faint"))
        left.addLayout(acts)

    def _groups(self):
        clear_layout(self.groups)
        if not self.result:
            return
        for app, name in S.APP_NAMES.items():
            items = [i for i in self.result["items"] if i["app"] == app]
            if not items:
                continue
            card = Card(padding=16, spacing=2)
            total = sum(i["size"] for i in items)
            allbox = QCheckBox("Select all")
            allbox.setChecked(all(i["id"] in self.selected for i in items))
            rows = [ItemRow(self, i) for i in items]

            def set_all(on, rows=rows):
                for r in rows:
                    r.box.setChecked(on)
            allbox.toggled.connect(set_all)
            card.lay.addLayout(hbox(IconBadge(app, APP_COLORS.get(app, C["accent"]), 28, 15), label(name, "H2"),
                                    label(fmt_bytes(total), "Muted"), None, allbox, spacing=10))
            for r in rows:
                card.lay.addWidget(r)
            self.groups.addWidget(card)

    def _auto(self):
        clear_layout(self.auto.lay)
        st = S.settings()
        pro = S.pro()
        self.auto.lay.addLayout(hbox(label("Keep it clean automatically", "H2"), pro_tag(), None, spacing=8))
        self.auto.lay.addWidget(label("ProjectIQ checks once a week and clears the caches of projects you haven't "
                                      "opened in a while, and warns you before a drive fills up — including in "
                                      "the middle of a render.", "Muted", wrap=True))
        auto = QCheckBox("Clear caches of projects not used for")
        auto.setChecked(st["auto"] and pro)
        days = QSpinBox()
        days.setRange(7, 365)
        days.setValue(st["days"])
        days.setSuffix(" days")
        days.setMinimumSize(110, 34)
        warn = QCheckBox("Warn me when a drive has less than")
        warn.setChecked(st["warn"] and pro)
        gb = QSpinBox()
        gb.setRange(5, 500)
        gb.setValue(st["low_gb"])
        gb.setSuffix(" GB free")
        gb.setMinimumSize(130, 34)
        from ...core.db import get_db

        def gate(box, key):
            def f(on):
                if on and not S.pro() and not require_pro(S.PRO, self):
                    box.blockSignals(True)
                    box.setChecked(False)
                    box.blockSignals(False)
                    return
                get_db().set_setting(key, bool(on))
            return f
        auto.toggled.connect(gate(auto, "space.auto"))
        warn.toggled.connect(gate(warn, "space.warn"))
        days.valueChanged.connect(lambda v: get_db().set_setting("space.auto_days", int(v)))
        gb.valueChanged.connect(lambda v: get_db().set_setting("space.low_gb", int(v)))
        self.auto.lay.addLayout(hbox(auto, days, None, spacing=8))
        self.auto.lay.addLayout(hbox(warn, gb, None, spacing=8))
        if pro and st["last_auto"]:
            self.auto.lay.addWidget(label("Last automatic cleanup: " +
                                          time.strftime("%d %b %H:%M", time.localtime(st["last_auto"])), "Faint"))

    def _where(self):
        clear_layout(self.where.lay)
        self.where.lay.addLayout(hbox(label("Where ProjectIQ looks", "H2"), None,
                                      button("Add folder…", None, "folder-plus", on_click=self.add_folder),
                                      spacing=8))
        self.where.lay.addWidget(label("Your project folders (from what you've opened and analysed), your library "
                                       "folders and any folder you add — plus the apps' own cache folders on this "
                                       "computer. Add a drive like D:\\ to search all of it.", "Faint", wrap=True))
        mine = S.user_folders()
        for f in (self.result or {}).get("roots") or S.search_roots():
            row = hbox(label(f, "Muted"), None, spacing=8)
            if f in mine:
                row.addWidget(button("Remove", "Ghost", on_click=lambda _=False, f=f: self.remove_folder(f)))
            self.where.lay.addLayout(row)

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Add a folder to search")
        if d:
            S.set_user_folders(S.user_folders() + [d])
            self.scan()

    def remove_folder(self, f: str):
        S.set_user_folders([x for x in S.user_folders() if x != f])
        self._where()


# ---------------------------------------------------------------------- background (Pro)
class Watcher:
    """Runs in the main window: a low-space warning (every 10 min, at most once per drive every 6 h) and the
    weekly automatic cleanup (Pro)."""

    def __init__(self, parent):
        self._warned: dict[str, float] = {}
        self._busy = False
        self.timer = QTimer(parent)
        self.timer.setInterval(10 * 60 * 1000)
        self.timer.timeout.connect(self.check)
        self.timer.start()
        QTimer.singleShot(90 * 1000, self.check)

    def check(self):
        if not S.pro():
            return
        st = S.settings()
        if st["warn"]:
            now = time.time()
            for d in S.low_drives(st["low_gb"]):
                if now - self._warned.get(d["mount"], 0) > 6 * 3600:
                    self._warned[d["mount"]] = now
                    state.notify.emit("Drive almost full",
                                      f"{d['mount']} has {fmt_bytes(d['free'])} left. Space Saver can clear the "
                                      "apps' caches to make room.")
        if S.auto_due() and not self._busy:
            self._busy = True

            def done(res):
                self._busy = False
                if res["freed"] > 0:
                    state.notify.emit("Space Saver", f"Cleared old caches and freed {fmt_bytes(res['freed'])}.")

            def fail(_):
                self._busy = False
            run_bg(lambda progress=None, cancel=None: S.run_auto(progress, cancel), done, fail)
