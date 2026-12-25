"""Space Saver: finds the apps' caches next to projects, measures them, and only ever deletes real caches."""
import os
import time

import pytest

from projectiq.core import db as dbmod
from projectiq.core import spacesaver as S


@pytest.fixture
def fresh_db(tmp_path):
    old = dbmod._db
    dbmod._db = dbmod.Database(tmp_path / "t.db")
    yield dbmod._db
    dbmod._db = old


def _w(p, size=1000, age_days=0):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    t = time.time() - age_days * 86400
    os.utime(p, (t, t))
    return p


@pytest.fixture
def film(tmp_path, fresh_db, monkeypatch):
    monkeypatch.setattr(S, "global_locations", lambda: [])
    monkeypatch.setattr(S, "running_apps", lambda: set())
    root = tmp_path / "work"
    _w(root / "shot" / "scene.blend", 50, age_days=200)
    _w(root / "shot" / "blendcache_scene" / "a.bphys", 5000, age_days=200)
    _w(root / "shot" / "cache_fluid_1234" / "data" / "f.vdb", 7000, age_days=200)
    _w(root / "shot" / "scene.blend1", 40)
    _w(root / "shot" / "scene.blend2", 40)
    _w(root / "edit" / "CacheClip" / "c.dvcc", 9000)
    _w(root / "edit" / "ProxyMedia" / "p.mov", 3000)
    _w(root / "game" / "Game.uproject", 10)
    _w(root / "game" / "DerivedDataCache" / "d.udd", 8000)
    _w(root / "game" / "Intermediate" / "i.obj", 2000)
    _w(root / "game" / "Saved" / "Logs" / "l.log", 100)
    _w(root / "notgame" / "Intermediate" / "keep.txt", 100)          # no .uproject next to it: not a cache
    S.set_user_folders([str(root)])
    return root


def _by(items):
    return {(i["kind"], os.path.basename(i["paths"][0])): i for i in items}


def test_scan_finds_every_kind_and_measures_it(film):
    res = S.scan(roots=[str(film)])
    got = _by(res["items"])
    assert ("blender_sim", "blendcache_scene") in got and got[("blender_sim", "blendcache_scene")]["size"] == 5000
    assert ("blender_fluid", "cache_fluid_1234") in got
    assert ("resolve_cache", "CacheClip") in got and ("resolve_proxy", "ProxyMedia") in got
    assert ("unreal_ddc", "DerivedDataCache") in got and ("unreal_intermediate", "Intermediate") in got
    assert ("unreal_logs", "Logs") in got
    assert not any("notgame" in i["paths"][0] for i in res["items"])
    backup = next(i for i in res["items"] if i["kind"] == "blender_backup")
    assert len(backup["paths"]) == 2 and not backup["safe"]                # offered, never ticked by default
    assert not got[("resolve_proxy", "ProxyMedia")]["safe"]
    sim = got[("blender_sim", "blendcache_scene")]
    assert sim["project"].endswith("scene.blend")
    assert res["safe_bytes"] == sum(i["size"] for i in res["items"] if i["safe"])


def test_clean_frees_space_and_keeps_projects(film):
    items = [i for i in S.scan(roots=[str(film)])["items"] if i["safe"]]
    res = S.clean(items)
    assert res["freed"] >= 5000 + 7000 + 9000 + 8000 + 2000 + 100
    assert not (film / "shot" / "blendcache_scene").exists() and not (film / "game" / "DerivedDataCache").exists()
    assert (film / "shot" / "scene.blend").exists() and (film / "game" / "Game.uproject").exists()
    assert (film / "shot" / "scene.blend1").exists() and (film / "edit" / "ProxyMedia").exists()   # not chosen
    assert S.settings()["freed_total"] >= res["freed"]


def test_never_deletes_a_folder_holding_a_project(film):
    _w(film / "edit" / "CacheClip" / "oops.drp", 10)
    item = next(i for i in S.scan(roots=[str(film)])["items"] if i["kind"] == "resolve_cache")
    res = S.clean([item])
    assert (film / "edit" / "CacheClip" / "oops.drp").exists()
    assert res["freed"] == 0 and "project file" in res["skipped"][0][1]


def test_skips_caches_of_an_open_app(film, monkeypatch):
    monkeypatch.setattr(S, "running_apps", lambda: {"unreal": "is open. Close it, then clear again"})
    items = [i for i in S.scan(roots=[str(film)])["items"] if i["app"] == "unreal"]
    res = S.clean(items)
    assert res["freed"] == 0 and (film / "game" / "DerivedDataCache").exists()
    assert all("Close it, then clear again" in why for _, why in res["skipped"])


def test_refuses_renamed_or_protected_targets(film, tmp_path):
    item = next(i for i in S.scan(roots=[str(film)])["items"] if i["kind"] == "blender_sim")
    assert S.check_target(item, str(tmp_path)) is not None                  # not a cache's name
    assert S.check_target(item, os.path.abspath(os.sep)) is not None        # drive root
    assert S.check_target(item, str(film / "shot" / "scene.blend")) is not None


def test_auto_cleanup_only_takes_old_safe_caches(film):
    items = S.scan(roots=[str(film)])["items"]
    old = S.auto_candidates(items, 60)
    kinds = {i["kind"] for i in old}
    assert "blender_sim" in kinds and "blender_fluid" in kinds               # project untouched for 200 days
    assert "resolve_cache" not in kinds and "blender_backup" not in kinds    # recent / not safe


def test_drives_report_space():
    ds = S.drives()
    assert ds and all(d["total"] >= d["free"] > 0 for d in ds)


def test_page_lists_caches_by_app(film):
    from PySide6.QtWidgets import QApplication, QLabel
    QApplication.instance() or QApplication([])
    from projectiq.ui.pages.spacesaver import ItemRow, SpaceSaverPage
    page = SpaceSaverPage()
    res = S.scan(roots=[str(film)])
    page.result = res
    page.selected = {i["id"] for i in res["items"] if i["safe"]}
    page._render()
    rows = page.findChildren(ItemRow)
    assert len(rows) == len(res["items"])
    assert sum(r.box.isChecked() for r in rows) == sum(1 for i in res["items"] if i["safe"])
    text = " ".join(lb.text() for lb in page.findChildren(QLabel))
    for app in ("Blender", "DaVinci Resolve", "Unreal Engine"):
        assert app in text
    assert "can be freed safely" in text
    page.close()


class _P:
    def __init__(self, pid, name, cmd=(), cpu=0):
        self.info, self.pid, self.cpu, self.alive = {"pid": pid, "name": name, "cmdline": list(cmd)}, pid, cpu, True

    def cpu_percent(self, _s):
        return self.cpu

    def terminate(self):
        self.alive = False


def test_a_closed_app_that_left_a_process_behind_is_not_open(monkeypatch):
    """Resolve and Blender showed as open although only hidden leftovers were running."""
    import psutil
    from projectiq.core import activity
    procs = [_P(1, "Resolve.exe"), _P(2, "blender.exe"), _P(3, "blender.exe", ["blender", "-b", "a.blend", "-a"]), _P(4, "AfterFX.exe"),
             _P(5, "resolve-helper.exe")]
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setattr(activity, "_windows_titles", lambda: ({4: ["Adobe After Effects"]}, None, None))
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: [p for p in procs if p.alive])
    st = S.app_states()
    assert st["resolve"] == {"state": "left over", "pids": [1]}
    assert st["blender"] == {"state": "rendering", "pids": [3]} and st["aftereffects"]["state"] == "open"
    monkeypatch.setattr(psutil, "Process", lambda pid: next(p for p in procs if p.pid == pid))
    monkeypatch.setattr(psutil, "wait_procs", lambda ps, timeout=0: (ps, []))
    procs[2].alive = False
    procs[0].cpu = 60                                                        # still saving: hands off
    assert S.end_leftovers(["resolve"]) == ["resolve"] and procs[0].alive
    procs[0].cpu = 0
    assert S.end_leftovers(["resolve", "aftereffects"]) == ["aftereffects"] and not procs[0].alive and procs[3].alive
    assert "resolve" not in S.running_apps()
