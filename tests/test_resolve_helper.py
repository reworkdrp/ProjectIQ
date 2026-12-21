"""Resolve background checks run in a helper process: a crash in Resolve's scripting library can't take ProjectIQ
down, and after one the app leaves Resolve alone for a while."""
import json
import subprocess
import sys

import pytest

from projectiq.integrations.resolve import live


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.delenv(live.HELPER_ENV, raising=False)
    monkeypatch.setattr(live, "_helper", {"at": 0.0, "value": (None, None), "backoff_until": 0.0})
    monkeypatch.setattr(live, "resolve_running", lambda: True)

    def never(*a, **k):
        raise AssertionError("Resolve's library was loaded inside ProjectIQ")
    monkeypatch.setattr(live, "_load_fusionscript", never)


def test_answer_comes_from_the_helper(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        assert kw["env"][live.HELPER_ENV] == "1" and "--resolve-task-cli" in cmd
        out = cmd[cmd.index("--out") + 1]
        json.dump({"ok": True, "task": "Color", "detail": "Timeline 1"}, open(out, "w"))
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert live.current_task() == ("Color", "Timeline 1")
    assert live.current_task() == ("Color", "Timeline 1") and len(calls) == 1      # cached between checks


def test_a_crashing_helper_is_contained_and_backs_off(monkeypatch):
    calls = []

    def crash(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 3221225477)                        # access violation
    monkeypatch.setattr(subprocess, "run", crash)
    assert live.current_task() == (None, None)
    live._helper["at"] = 0.0                                                        # even past the poll interval…
    assert live.current_task() == (None, None) and len(calls) == 1                 # …it waits out the back-off


def test_helper_mode_talks_to_resolve_directly(monkeypatch):
    monkeypatch.setenv(live.HELPER_ENV, "1")
    monkeypatch.setattr(live, "_current_task_here", lambda: ("Edit", "Cut A"))
    assert live.current_task() == ("Edit", "Cut A")


def test_cli_runs_the_helper(tmp_path, monkeypatch):
    from projectiq import cli
    monkeypatch.setattr(live, "_current_task_here", lambda: ("Deliver", None))
    out = tmp_path / "r.json"
    assert cli.wants_cli(["x", "--resolve-task-cli"])
    assert cli.run(["x", "--resolve-task-cli", "--out", str(out)]) == 0
    assert json.loads(out.read_text())["task"] == "Deliver"
