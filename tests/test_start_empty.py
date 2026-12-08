"""Opening the app never jumps into the last project from a previous session; a project analysed in this
session still carries over to Fix / Scene Doctor."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(__file__))

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from test_pro import _report, fresh_db  # noqa: E402,F401
from projectiq.ui.state import state  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _save(db, when):
    pid = db.upsert_project("C:/Projects/Secret Folder/scene.blend", "blender")
    rid = db.save_report(pid, _report())
    db.execute("UPDATE reports SET created_at=? WHERE id=?", (when, rid))
    return rid


@pytest.mark.parametrize("page", ["fix", "doctor"])
def test_old_project_is_not_reopened_on_start(app, fresh_db, page, monkeypatch):
    from projectiq.ui.pages.enhance import EnhancePage
    from projectiq.ui.pages.fix import FixPage
    monkeypatch.setattr(state, "started", 2_000_000_000.0)
    _save(fresh_db, 1_900_000_000.0)                    # analysed in an earlier session
    p = FixPage("fix") if page == "fix" else EnhancePage("doctor")
    p.on_show()
    assert p.report_id is None and p.picker.currentIndex() == 0   # starts on "Choose an analysed project…"
    assert p.picker.count() == 2                                  # still listed, one click away
    rid = _save(fresh_db, 2_000_000_100.0)              # analysed now, in this session
    p2 = FixPage("fix") if page == "fix" else EnhancePage("doctor")
    p2.on_show()
    assert p2.report_id == rid
