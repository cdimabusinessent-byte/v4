from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.config import Settings


def _patch_worker(monkeypatch, *, terminal_path, algo_enabled=None, profile_path=None, login_ok=True, wrong_account=False, profile_login=123, profile_server="srv"):
    import app.mt5_worker as w

    lease = MagicMock()
    lease.fencing_token = 1

    class FakeLeaseService:
        def acquire(self, db, scope, profile_id, worker_id):
            return lease

        def release(self, db, scope, profile_id, worker_id, token):
            return True

        def heartbeat(self, *a, **k):
            return lease

    class FakeClient:
        async def get_account_info(self):
            if not login_ok:
                raise RuntimeError("login failed")
            if wrong_account:
                return {"login": 999, "server": "other"}
            return {"login": profile_login, "server": profile_server}

    class FakeProfileService:
        def __init__(self, settings):
            self.settings = settings
            self.mt5_client_factory = lambda s: FakeClient()

        def build_worker_settings(self, db, profile_id, scope):
            return Settings(database_url="sqlite:///:memory:", mt5_terminal_path=terminal_path)

        async def refresh_algo_trading_status(self, db, profile_id, scope):
            prof = MagicMock()
            prof.algo_trading_enabled = algo_enabled
            self._profile = prof

        def get_profile(self, db, profile_id, scope):
            prof = MagicMock()
            prof.algo_trading_enabled = algo_enabled
            prof.login = profile_login
            prof.server = profile_server
            return prof

    monkeypatch.setattr(w, "Mt5WorkerLeaseService", lambda *a, **k: FakeLeaseService())
    monkeypatch.setattr(w, "Mt5ProfileService", FakeProfileService)
    monkeypatch.setattr(w, "get_settings", lambda: Settings(database_url="sqlite:///:memory:", mt5_terminal_path=terminal_path))
    monkeypatch.setattr(w, "ensure_database_schema", lambda: None)

    # WorkerSessionLocal returns a mock db
    db = MagicMock()
    monkeypatch.setattr(w, "WorkerSessionLocal", lambda: db)
    return db


def test_worker_missing_terminal_fails_closed(monkeypatch):
    _patch_worker(monkeypatch, terminal_path=str(Path("missing.exe")), algo_enabled=True)
    import app.mt5_worker as w
    with pytest.raises(RuntimeError, match="terminal not found|MT5 terminal"):
        asyncio.run(w.run_worker_loop(tenant_id="t1", profile_id=1))


def test_worker_auto_trading_off_fails_closed(monkeypatch):
    existing = Path("terminal64.exe")
    existing.write_text("stub")
    try:
        _patch_worker(monkeypatch, terminal_path=str(existing), algo_enabled=False)
        import app.mt5_worker as w
        with pytest.raises(RuntimeError, match="AutoTrading"):
            asyncio.run(w.run_worker_loop(tenant_id="t1", profile_id=1))
    finally:
        existing.unlink(missing_ok=True)


def test_worker_does_not_use_another_profiles_terminal(monkeypatch):
    # Two profiles with different paths: each resolves its own.
    from app.services.mt5_profiles import Mt5ProfileService
    from app.config import Settings
    from pathlib import Path
    import tempfile
    d = tempfile.mkdtemp()
    p1 = Path(d) / "p1.exe"; p1.write_text("x")
    p2 = Path(d) / "p2.exe"; p2.write_text("x")
    s = Settings(database_url="sqlite:///:memory:", saas_multi_tenant=True)
    svc = Mt5ProfileService(s)
    # profile 1 path
    assert svc._resolve_terminal_path(str(p1)) == str(p1)
    assert svc._resolve_terminal_path(str(p2)) == str(p2)


def test_worker_login_failure_fails_closed(monkeypatch):
    _patch_worker(monkeypatch, terminal_path=str(Path("terminal64.exe").resolve()) if Path("terminal64.exe").exists() else "terminal64.exe", algo_enabled=True, login_ok=False)
    # ensure file exists
    Path("terminal64.exe").write_text("stub")
    try:
        import app.mt5_worker as w
        with pytest.raises(RuntimeError, match="login failed|MT5 login"):
            asyncio.run(w.run_worker_loop(tenant_id="t1", profile_id=1))
    finally:
        Path("terminal64.exe").unlink(missing_ok=True)


def test_worker_wrong_account_fails_closed(monkeypatch):
    Path("terminal64.exe").write_text("stub")
    try:
        _patch_worker(monkeypatch, terminal_path="terminal64.exe", algo_enabled=True, wrong_account=True)
        import app.mt5_worker as w
        with pytest.raises(RuntimeError, match="wrong account|wrong server"):
            asyncio.run(w.run_worker_loop(tenant_id="t1", profile_id=1))
    finally:
        Path("terminal64.exe").unlink(missing_ok=True)
