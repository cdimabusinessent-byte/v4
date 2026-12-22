from __future__ import annotations

import subprocess
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import app.desktop_connector as dc


def _active_profile(profile_id: int = 1):
    return SimpleNamespace(id=profile_id, tenant_id="tenant", label="Profile", is_active=True)


def test_connector_auto_starts_active_profile(monkeypatch):
    dc.workers.clear()
    profile = _active_profile(1)
    monkeypatch.setattr(dc, "_profiles", lambda: [profile])
    fake_proc = MagicMock()
    fake_proc.poll.return_value = None
    monkeypatch.setattr(subprocess, "Popen", lambda cmd: fake_proc)

    dc._start_worker(profile)

    assert 1 in dc.workers
    assert dc._running(1) is True
    assert dc._status_text(1) == "Running"


def test_connector_crash_backoff(monkeypatch):
    dc.workers.clear()
    profile = _active_profile(2)
    fake_proc = MagicMock()
    fake_proc.poll.return_value = 1
    fake_proc.returncode = 1
    dc.workers[2] = dc.WorkerState(process=fake_proc, restarts=0)

    monkeypatch.setattr(subprocess, "Popen", MagicMock())
    monkeypatch.setattr(time, "time", lambda: 1000.0)

    for _ in range(dc.MAX_RESTARTS):
        dc._start_worker(profile)

    state = dc.workers[2]
    assert state.crashed is True
    assert state.restarts == dc.MAX_RESTARTS
    assert state.last_exit_code == 1


def test_connector_manual_start_resets(monkeypatch):
    dc.workers.clear()
    profile = _active_profile(3)
    fake_old = MagicMock()
    fake_old.poll.return_value = 1
    fake_old.returncode = 1
    dc.workers[3] = dc.WorkerState(process=fake_old, restarts=dc.MAX_RESTARTS, crashed=True, last_exit_code=1)

    fake_new = MagicMock()
    fake_new.poll.return_value = None
    monkeypatch.setattr(subprocess, "Popen", lambda cmd: fake_new)
    monkeypatch.setattr(dc, "_profiles", lambda: [profile])

    dc._start_worker(profile, reset=True)

    state = dc.workers[3]
    assert state.crashed is False
    assert state.restarts == 0
    assert state.last_exit_code is None
    assert state.process is fake_new
    assert dc._status_text(3) == "Running"


def test_connector_inactive_profile_not_started(monkeypatch):
    dc.workers.clear()
    profile = SimpleNamespace(id=4, tenant_id="tenant", label="Inactive", is_active=False)
    monkeypatch.setattr(dc, "_profiles", lambda: [profile])
    fake_popen = MagicMock()
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    dc._start_worker(profile)

    assert 4 not in dc.workers
    assert dc._status_text(4) == "Not started"
    fake_popen.assert_not_called()
