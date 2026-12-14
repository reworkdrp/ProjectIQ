"""Project-time tracking and the statistic pop-ups."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="piq_test_"))

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from test_pro import fresh_db  # noqa: E402,F401
from projectiq.core import activity as act  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _wait(app, cond, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end and not cond():
        app.processEvents()
        time.sleep(0.02)
    return cond()


# ----------------------------------------------------------------------------- window titles
@pytest.fixture(autouse=True)
def _instant_sessions(monkeypatch):
    monkeypatch.setattr(act, "CONFIRM_POLLS", 1)


@pytest.mark.parametrize("app_id,title,name,path,unsaved", [
    # Blender 4.1+ (projects.blender.org PR #113560): name without extension, full path in brackets, version last
    ("blender", r"* scene [C:\Projects\Shot 01\scene.blend] - Blender 4.2", "scene.blend",
     r"C:\Projects\Shot 01\scene.blend", True),
    ("blender", r"scene [C:\Projects\scene.blend] - Blender 4.3 LTS", "scene.blend", r"C:\Projects\scene.blend", False),
    # Blender 4.0: file name, then the folder in brackets
    ("blender", r"*scene.blend [C:\Projects\Shot 01\] - Blender 4.0", "scene.blend",
     r"C:\Projects\Shot 01\scene.blend", True),
    ("blender", r"Blender [C:\Projects\Shot 01\scene.blend]", "scene.blend", r"C:\Projects\Shot 01\scene.blend", False),
    ("blender", r"Blender* [C:\Projects\scene.blend]", "scene.blend", r"C:\Projects\scene.blend", True),
    ("blender", r"* scene.blend - C:\Projects\Shot 01\ - Blender 4.2", "scene.blend",
     r"C:\Projects\Shot 01\scene.blend", True),
    ("blender", r"scene.blend - C:\Projects\ - Blender 4.3", "scene.blend", r"C:\Projects\scene.blend", False),
    ("blender", "scene.blend - Blender 4.2", "scene.blend", None, False),
    ("blender", r"Blender 4.2 - C:\work\car.blend", "car.blend", r"C:\work\car.blend", False),
    ("aftereffects", r"Adobe After Effects 2025 - C:\AE\promo.aep *", "promo.aep", r"C:\AE\promo.aep", True),
    ("aftereffects", r"Adobe After Effects 2024 - C:\AE\promo.aep", "promo.aep", r"C:\AE\promo.aep", False),
    ("aftereffects", "Adobe After Effects 2025 - promo.aep", "promo.aep", None, False),
    ("resolve", "DaVinci Resolve - Wedding Edit", "Wedding Edit", None, None),
    ("resolve", "DaVinci Resolve Studio - Music Video", "Music Video", None, None),
    ("resolve", "DaVinci Resolve Studio 19.1 - Music Video", "Music Video", None, None),
])
def test_parse_title(app_id, title, name, path, unsaved):
    r = act.parse_title(app_id, title)
    assert r is not None, title
    assert r["name"] == name
    assert r["path"] == path
    assert r["unsaved"] == unsaved


@pytest.mark.parametrize("app_id,title", [
    ("blender", "Blender"), ("blender", "Blender 4.2"), ("blender", "Blender [Unsaved]"), ("blender", ""),
    ("blender", "(Unsaved) - Blender 4.2"), ("blender", "* (Unsaved) - Blender 4.2"),
    ("blender", "Blender - Unsupported Graphics Card Configuration"),
    ("resolve", "DaVinci Resolve"), ("resolve", "DaVinci Resolve - Project Manager"),
    ("aftereffects", "Adobe After Effects 2025"), ("aftereffects", "Adobe After Effects 2025 - Untitled Project.aep"),
])
def test_parse_title_without_project(app_id, title):
    assert act.parse_title(app_id, title) is None


def test_formatting():
    assert act.fmt_dur(30) == "under a minute"
    assert act.fmt_dur(45 * 60) == "45 min"
    assert act.fmt_dur(2 * 3600 + 5 * 60) == "2h 05m"
    assert act.fmt_size(1536) == "2 KB"
    assert act.fmt_size(300 * 1024 ** 2) == "300.0 MB"


def test_scan_runs_without_error(fresh_db):
    snap = act.scan_open_projects(fresh_db)
    assert "items" in snap and isinstance(snap["items"], list)


def test_resolve_path_from_project_list(fresh_db, tmp_path):
    f = tmp_path / "shot.blend"
    f.write_bytes(b"BLENDER")
    fresh_db.upsert_project(str(f), "blender")
    assert act.resolve_path("blender", "shot.blend", fresh_db, recent=[]) == str(f)
    other = tmp_path / "other.blend"
    other.write_bytes(b"x")
    assert act.resolve_path("blender", "other.blend", fresh_db, recent=[str(other)]) == str(other)
    assert act.resolve_path("blender", "missing.blend", fresh_db, recent=[]) is None


# ----------------------------------------------------------------------------- tracker
def _snap(*items, idle=0.0, ram=16 * 1024 ** 3):
    return {"items": list(items), "idle": idle, "ram_total": ram}


def _item(path=None, name="scene.blend", app="blender", unsaved=False, fg=True, rss=1024 ** 3):
    return {"app": app, "name": name, "path": path, "unsaved": unsaved, "pid": 42, "rss": rss, "foreground": fg}


def test_session_lifecycle_and_stats(fresh_db, tmp_path):
    f = tmp_path / "scene.blend"
    f.write_bytes(b"x" * 1000)
    tr = act.ActivityTracker(fresh_db)
    fresh_db.set_setting("notify.milestone_minutes", 60)
    fresh_db.set_setting("notify.save_reminder_minutes", 0)
    t0 = time.time() - 4 * 3600
    out = tr.poll(_snap(_item(str(f))), t0)
    assert [n.kind for n in out] == ["session_start"]
    assert "First session" in out[0].body
    kinds = []
    t = t0
    for _ in range(int(3700 / 15)):
        t += 15
        kinds += [n.kind for n in tr.poll(_snap(_item(str(f))), t)]
    assert kinds.count("milestone") == 1
    s = next(iter(tr.live.values()))
    assert s["active"] == pytest.approx(t - t0, abs=1)
    # the window disappears → the session ends after the grace period with a summary
    assert tr.poll(_snap(), t + 15) == []
    end = tr.poll(_snap(), t + act.END_GRACE + 1)
    assert [n.kind for n in end] == ["session_end"]
    assert "Worked 1h 01m" in end[0].body and "open 1h 01m" in end[0].body
    row = fresh_db.one("SELECT * FROM work_sessions")
    assert row["ended_at"] == pytest.approx(t)
    # reopening reports the time already spent
    again = tr.poll(_snap(_item(str(f))), t + 3600)
    assert again[0].kind == "session_start" and "1h 01m" in again[0].body and "1 session" in again[0].body
    summary = act.project_summary(fresh_db)
    assert summary[0]["sessions"] == 2 and summary[0]["name"] == "scene.blend"


def test_idle_and_background_time_is_not_active(fresh_db):
    tr = act.ActivityTracker(fresh_db)
    t = 1_000_000.0
    tr.poll(_snap(_item(None, fg=True)), t)
    tr.poll(_snap(_item(None, fg=False)), t + 15)           # another app in front
    tr.poll(_snap(_item(None, fg=True), idle=600), t + 30)  # away from the keyboard
    tr.poll(_snap(_item(None, fg=True), idle=5), t + 45)
    s = next(iter(tr.live.values()))
    assert s["active"] == pytest.approx(15)


def test_save_reminder_and_save_detection(fresh_db, tmp_path):
    f = tmp_path / "comp.aep"
    f.write_bytes(b"x")
    old = time.time() - 3600
    os.utime(f, (old, old))
    fresh_db.set_setting("notify.save_reminder_minutes", 15)
    fresh_db.set_setting("notify.milestone_minutes", 0)
    tr = act.ActivityTracker(fresh_db)
    t = time.time()
    tr.poll(_snap(_item(str(f), "comp.aep", "aftereffects", unsaved=True)), t)
    got = []
    for i in range(1, 70):
        got += tr.poll(_snap(_item(str(f), "comp.aep", "aftereffects", unsaved=True)), t + i * 15)
    saves = [n for n in got if n.kind == "save"]
    assert len(saves) == 1 and saves[0].level == "warning" and "Ctrl+S" in saves[0].body
    # a save resets the reminder and is counted
    os.utime(f, (t + 70 * 15, t + 70 * 15))
    tr.poll(_snap(_item(str(f), "comp.aep", "aftereffects", unsaved=False)), t + 71 * 15)
    s = next(iter(tr.live.values()))
    assert s["saves"] == 1 and s["active_since_save"] == 0
    # title says everything is saved → no nag even after a long time
    later = []
    for i in range(72, 200):
        later += tr.poll(_snap(_item(str(f), "comp.aep", "aftereffects", unsaved=False)), t + i * 15)
    assert not [n for n in later if n.kind == "save"]


def test_memory_growth_and_dnd(fresh_db, tmp_path):
    f = tmp_path / "big.blend"
    f.write_bytes(b"x" * (60 * 1024 ** 2))
    fresh_db.set_setting("notify.milestone_minutes", 0)
    tr = act.ActivityTracker(fresh_db)
    t = time.time()
    tr.poll(_snap(_item(str(f), "big.blend", rss=1024 ** 3)), t)
    out = tr.poll(_snap(_item(str(f), "big.blend", rss=int(12 * 1024 ** 3))), t + 15)
    assert [n.kind for n in out] == ["memory"] and out[0].level == "warning"
    assert tr.poll(_snap(_item(str(f), "big.blend", rss=int(12 * 1024 ** 3))), t + 30) == []
    out = tr.poll(_snap(_item(str(f), "big.blend", rss=int(15 * 1024 ** 3))), t + 45)
    assert [n.level for n in out] == ["critical"]
    with open(f, "ab") as fh:
        fh.write(b"x" * (70 * 1024 ** 2))
    out = tr.poll(_snap(_item(str(f), "big.blend")), t + 60)
    assert [n.kind for n in out] == ["growth"]
    fresh_db.set_setting("notify.dnd", True)
    tr2 = act.ActivityTracker(fresh_db)
    assert tr2.poll(_snap(_item(None, "other.blend")), t + 75) == []
    assert len(tr2.live) == 1  # still timing


def test_sleep_gap_splits_sessions(fresh_db):
    tr = act.ActivityTracker(fresh_db)
    t = time.time() - 7200
    tr.poll(_snap(_item(None)), t)
    tr.poll(_snap(_item(None)), t + 15)
    tr.poll(_snap(_item(None)), t + 15 + act.SLEEP_GAP + 60)
    rows = fresh_db.query("SELECT * FROM work_sessions ORDER BY id")
    assert len(rows) == 2 and rows[0]["last_seen"] - rows[0]["started_at"] == pytest.approx(15)


def test_crash_leftovers_are_closed(fresh_db):
    tr = act.ActivityTracker(fresh_db)
    tr.poll(_snap(_item(None)), time.time())
    act.ActivityTracker(fresh_db)  # next launch
    assert fresh_db.one("SELECT COUNT(*) AS n FROM work_sessions WHERE ended_at IS NULL")["n"] == 0


def test_daily_totals_and_today(fresh_db):
    now = time.time()
    ins = ("INSERT INTO work_sessions(app,name,path,project_key,started_at,last_seen,ended_at,active_seconds) "
           "VALUES(?,?,NULL,?,?,?,?,?)")
    fresh_db.execute(ins, ("blender", "a.blend", "k", now - 1800, now - 600, now - 600, 900))
    fresh_db.execute(ins, ("blender", "a.blend", "k", now - 3 * 86400, now - 3 * 86400 + 3600,
                           now - 3 * 86400 + 3600, 3000))
    days = act.daily_totals(fresh_db, 7, now)
    assert len(days) == 7 and sum(v for _, v in days) == pytest.approx(900 + 3000, abs=1)
    assert act.today_seconds(fresh_db, now) == pytest.approx(900, abs=1)
    wk = act.week_stats(fresh_db, now)
    assert wk["sessions"] == 2 and wk["top"]["name"] == "a.blend" and wk["seconds"] == pytest.approx(3900, abs=1)


def test_overlapping_sessions_are_not_counted_twice(fresh_db):
    """Blender and Resolve open at the same time: open time is the span once; worked time is what was used."""
    now = time.time()
    ins = ("INSERT INTO work_sessions(app,name,path,project_key,started_at,last_seen,ended_at,active_seconds) "
           "VALUES(?,?,NULL,?,?,?,?,?)")
    fresh_db.execute(ins, ("blender", "a.blend", "a", now - 3600, now - 60, now - 60, 1200))
    fresh_db.execute(ins, ("resolve", "Edit", "r", now - 1800, now - 60, now - 60, 900))
    a, b = now - 4000, now
    assert act.open_between(fresh_db, a, b) == pytest.approx(3540, abs=1)        # not 3540 + 1740
    assert act.seconds_between(fresh_db, a, b) == pytest.approx(2100, abs=1)
    # half of a session inside the window gets half its worked time
    assert act.seconds_between(fresh_db, now - 1830, b, "a") == pytest.approx(600, abs=5)


def test_left_open_in_the_background_is_not_worked_time_but_renders_are(fresh_db):
    tr = act.ActivityTracker(fresh_db)
    t = 2_000_000.0
    for i in range(act.CONFIRM_POLLS + 1):
        tr.poll(_snap(_item(None, fg=False)), t + i * 15)
    s = next(iter(tr.live.values()))
    assert s["active"] == 0
    it = _item(None, fg=False)
    it["task"] = "Rendering"
    tr.poll(_snap(it), t + 200)
    assert s["active"] > 0                              # a running render counts
    tr.poll(_snap(_item(None, fg=True), idle=200), t + 260)
    assert s["active"] > 60                             # a few minutes without input (playback, thinking) counts


def test_notice_history(fresh_db):
    for i in range(3):
        act.save_notice(fresh_db, act.Notice("milestone", f"t{i}", "b", "blender"))
    assert act.unread_count(fresh_db) == 3
    assert [n["title"] for n in act.notices(fresh_db, 2)] == ["t2", "t1"]
    act.mark_all_read(fresh_db)
    assert act.unread_count(fresh_db) == 0
    act.clear_notices(fresh_db)
    assert act.notices(fresh_db) == []


# ----------------------------------------------------------------------------- UI
def test_popup_cards_stack_and_dismiss(app, fresh_db):
    from PySide6.QtWidgets import QWidget
    from projectiq.ui.notify import NotificationStack
    host = QWidget()
    host.resize(1200, 800)
    host.show()
    st = NotificationStack(host)
    hits = []
    cards = [st.push(act.Notice("milestone", f"Card {i}", "Open for 1h 00m", "blender", path="C:/x.blend",
                                action="analyse"), lambda a, n: hits.append(a)) for i in range(5)]
    _wait(app, lambda: False, 0.6)
    live = [c for c in st.cards if not c._closing]
    assert len(live) <= NotificationStack.MAX
    assert cards[-1].geometry().bottom() <= host.height()
    assert cards[-1].geometry().right() <= host.width() + 20
    titles = [lb.text() for lb in cards[-1].findChildren(QLabel)]
    assert "Card 4" in titles
    from PySide6.QtWidgets import QPushButton
    btn = next(b for b in cards[-1].findChildren(QPushButton) if b.text() == "Analyse now")
    btn.click()
    assert hits == ["analyse"]
    assert _wait(app, lambda: all(c._closing for c in cards) or len(st.cards) <= 3, 3)
    img = cards[3].grab()
    assert img.width() > 300
    host.close()


def test_main_window_activity_page_and_popup(app, fresh_db, tmp_path):
    from projectiq.ui.main_window import MainWindow
    f = tmp_path / "scene.blend"
    f.write_bytes(b"x")
    win = MainWindow()
    win.resize(1440, 900)
    win.show()
    win.activity.timer.stop()
    assert "activity" in win.pages and win.nav_buttons.get("monitor") is None   # Activity lives under the Command Centre
    shown = []
    win.popups.push = lambda n, cb=None: shown.append(n)
    t = time.time()
    win.activity.feed(_snap(_item(str(f))), t)
    assert win.activity.tracker.live
    assert len(shown) == 1 or not win.isActiveWindow()  # offscreen windows may not be "active"
    assert act.unread_count(fresh_db) == 1
    assert win.bell_badge.isVisible() is False or win.bell_badge.text() == "1"
    win.go("activity")
    page = win.pages["activity"]
    assert _wait(app, lambda: page._timer_labels, 3)
    s, clock, sub = page._timer_labels[0]
    assert clock.text().startswith("0:00:0")
    assert "Blender" in sub.text()
    assert act.unread_count(fresh_db) == 0
    texts = " ".join(lb.text() for lb in page.findChildren(QLabel))
    assert "scene.blend" in texts
    win.activity.feed(_snap(), t + act.END_GRACE + 5)
    assert not win.activity.tracker.live
    app.processEvents()
    assert _wait(app, lambda: any("Nothing open" in lb.text() for lb in page.findChildren(QLabel)), 3)
    win.activity.stop()
    win.close()


def test_second_launch_hands_over_to_running_app(app, tmp_path):
    from PySide6.QtCore import QObject, Signal
    from projectiq.ui import app as appmod

    class FakeState(QObject):  # isolated from the real signal hub (other windows may still be listening)
        analyse_path = Signal(str)
    state = FakeState()

    class FakeWin(QObject):
        def __init__(self):
            super().__init__()
            self.raised = 0

        def bring_to_front(self):
            self.raised += 1

    win = FakeWin()
    got = []
    state.analyse_path.connect(got.append)
    server = appmod._listen(win, state)
    try:
        import subprocess

        def launch(args):  # a second launch is a separate process, exactly like double-clicking the app
            code = ("import sys; sys.path.insert(0, %r); from PySide6.QtCore import QCoreApplication; "
                    "a = QCoreApplication([]); from projectiq.ui import app as m; "
                    "sys.exit(0 if m._forward_to_running(%r) else 3)") % (str(ROOT), args)
            p = subprocess.Popen([sys.executable, "-c", code])
            _wait(app, lambda: p.poll() is not None, 20)
            if p.poll() is None:
                p.kill()
                return None
            return p.returncode == 0
        f = str(tmp_path / "shot.blend")
        assert launch(["ProjectIQ.exe", f]) is True
        assert _wait(app, lambda: got, 3)
        assert got[-1] == f and win.raised >= 1
        before = win.raised
        assert launch(["ProjectIQ.exe", "--background"]) is True
        _wait(app, lambda: False, 0.3)
        assert win.raised == before  # a start-up launch doesn't pop the window open
    finally:
        server.close()
    app.processEvents()
    assert launch(["ProjectIQ.exe"]) is False


def test_after_effects_recent_project_fallback(tmp_path, monkeypatch):
    proj = tmp_path / "Promo Spot.aep"
    proj.write_bytes(b"RIFX")
    older = tmp_path / "old.aep"
    older.write_bytes(b"RIFX")
    d = tmp_path / "Adobe" / "After Effects" / "25.0"
    d.mkdir(parents=True)
    esc = lambda p: str(p).replace("\\", "\\\\")  # noqa: E731  (AE escapes backslashes)
    (d / "Adobe After Effects 25.0 Prefs.txt").write_text(
        '["Most Recently Used (MRU) Search v2"]\n'
        f'\t"MRU Project Path ID # 1, File Path" = "{esc(older)}"\n'
        f'\t"MRU Project Path ID # 0, File Path" = "{esc(proj)}"\n'
        '\t"MRU Project Path ID # 2, File Path" = "C:\\\\gone\\\\missing.aep"\n', encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert act._ae_recent_project() == str(proj)


def test_estimated_sessions_are_timed_quietly(fresh_db):
    """AE's recent list is a guess: time it, but never pop up about it."""
    tr = act.ActivityTracker(fresh_db)
    t = time.time()
    out = tr.poll(_snap({"app": "aftereffects", "name": "promo.aep", "path": None, "unsaved": None, "pid": 8,
                         "rss": 0, "foreground": True, "basis": "estimate"}), t)
    assert not [n for n in out if n.kind == "session_start"]
    assert {s["basis"] for s in tr.live.values()} == {"estimate"}
    end = tr.poll(_snap(), t + 3600)
    end = tr.poll(_snap(), t + 3600 + act.END_GRACE + 1)
    assert not [n for n in end if n.kind == "session_end"]


def test_project_must_be_seen_twice_before_a_popup(fresh_db, monkeypatch):
    monkeypatch.setattr(act, "CONFIRM_POLLS", 2)
    tr = act.ActivityTracker(fresh_db)
    t = time.time()
    flicker = _snap(_item(None, "flicker.blend"))
    assert tr.poll(flicker, t) == []          # one glimpse (a title flashing past): nothing
    assert tr.poll(_snap(), t + 15) == []
    assert tr.poll(flicker, t + 30) == [] and not tr.live
    out = tr.poll(flicker, t + 45)            # seen twice in a row: now it's really open
    assert [n.kind for n in out] == ["session_start"]


def test_reopening_soon_after_does_not_pop_up_again(fresh_db):
    tr = act.ActivityTracker(fresh_db)
    t = time.time()
    it = _snap(_item(None, "again.blend"))
    assert [n.kind for n in tr.poll(it, t)] == ["session_start"]
    tr.poll(_snap(), t + 15)
    tr.poll(_snap(), t + 15 + act.END_GRACE + 1)
    assert not tr.live
    assert [n for n in tr.poll(it, t + 120) if n.kind == "session_start"] == []
    assert tr.live  # still timed


def test_headless_and_own_processes_are_ignored():
    assert act._headless("blender", ["blender", "--background", "--factory-startup", "x.blend", "--python", "a.py"])
    assert act._headless("blender", ["blender.exe", "-b", "x.blend"])
    assert not act._headless("blender", ["blender.exe", "C:/shots/x.blend"])
    assert not act._headless("aftereffects", ["AfterFX.exe"])

    class P:
        def __init__(self, parents):
            self._p = parents

        def parents(self):
            return self._p

    class Me:
        pid = os.getpid()

    class Other:
        pid = 1

    assert act._ours(P([Me()])) and not act._ours(P([Other()]))


def test_analyse_open_project_buttons(app, fresh_db, tmp_path, monkeypatch):
    """Drop zone: Browse files + 'Analyse the project that's open in' Blender / Resolve / After Effects."""
    from PySide6.QtWidgets import QMessageBox, QPushButton
    from projectiq.core import activity
    from projectiq.ui.pages.analyse import DropZone
    dz = DropZone()
    texts = {b.text() for b in dz.findChildren(QPushButton)}
    assert {"Browse files…", "Blender", "DaVinci Resolve", "After Effects"} <= texts
    got, live, infos = [], [], []
    dz.dropped.connect(got.append)
    dz.live_requested = lambda: live.append(1)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: infos.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    f = tmp_path / "shot.blend"
    f.write_bytes(b"x")
    snaps = {"items": []}
    monkeypatch.setattr(activity, "scan_open_projects", lambda db=None, tracking=True: snaps)
    dz.analyse_open("blender")
    assert not got and "isn't running" in infos[-1]
    snaps["items"] = [{"app": "blender", "name": "untitled", "path": None, "unsaved": True, "basis": "app"}]
    dz.analyse_open("blender")
    assert not got and "hasn't been saved" in infos[-1]
    snaps["items"] = [{"app": "blender", "name": "shot.blend", "path": str(f), "unsaved": False, "basis": "title"}]
    dz.analyse_open("blender")
    assert got == [str(f)]
    snaps["items"] = [{"app": "aftereffects", "name": "promo.aep", "path": str(f), "unsaved": None,
                       "basis": "estimate"}]
    dz.analyse_open("aftereffects")
    assert got[-1] == str(f)
    dz.analyse_open("resolve")
    assert live == [1]
