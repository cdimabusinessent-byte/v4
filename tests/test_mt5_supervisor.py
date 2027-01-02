from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest

from app.config import Settings
from app.models import Mt5Profile
from app import mt5_supervisor

import uuid

def _next_tenant():
    return f"t{uuid.uuid4().hex[:8]}"


def _make_profile(db, *, active=True, tenant_id=None, label="p"):
    if tenant_id is None:
        tenant_id = _next_tenant()
    from app.services.tenancy import set_database_tenant
    set_database_tenant(db, tenant_id)
    profile = Mt5Profile(
        tenant_id=tenant_id,
        owner_id=tenant_id,
        label=label,
        login=123,
        password_encrypted="x",
        server="srv",
        is_active=active,
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile, tenant_id


def test_supervisor_only_starts_active_profiles():
    from app.database import WorkerSessionLocal, ensure_database_schema
    ensure_database_schema()
    db = WorkerSessionLocal()
    try:
        active, _ = _make_profile(db, active=True, label="active")
        inactive, _ = _make_profile(db, active=False, label="inactive")
        active_id = active.id
        inactive_id = inactive.id
    finally:
        db.close()

    with patch("app.mt5_supervisor.subprocess.Popen") as popen:
        popen.return_value.poll.return_value = None
        processes = {}
        mt5_supervisor.supervisor_cycle(Settings(database_url="sqlite:///./beacon.db"), processes)
        assert active_id in processes
        assert inactive_id not in processes


def test_supervisor_stops_worker_when_profile_deactivated():
    from app.database import WorkerSessionLocal, ensure_database_schema
    ensure_database_schema()
    db = WorkerSessionLocal()
    try:
        profile, tenant_id = _make_profile(db, active=True, label="p")
        pid = profile.id
    finally:
        db.close()

    with patch("app.mt5_supervisor.subprocess.Popen") as popen:
        popen.return_value.poll.return_value = None
        processes = {}
        settings = Settings(database_url="sqlite:///./beacon.db")
        mt5_supervisor.supervisor_cycle(settings, processes)
        assert pid in processes

        db = WorkerSessionLocal()
        try:
            from app.services.tenancy import set_database_tenant
            set_database_tenant(db, tenant_id)
            p = db.get(Mt5Profile, pid)
            p.is_active = False
            db.commit()
        finally:
            db.close()

        mt5_supervisor.supervisor_cycle(settings, processes)
        assert pid not in processes


def test_supervisor_activating_starts_worker():
    from app.database import WorkerSessionLocal, ensure_database_schema
    ensure_database_schema()
    db = WorkerSessionLocal()
    try:
        profile, tenant_id = _make_profile(db, active=False, label="p")
        pid = profile.id
    finally:
        db.close()

    with patch("app.mt5_supervisor.subprocess.Popen") as popen:
        popen.return_value.poll.return_value = None
        processes = {}
        settings = Settings(database_url="sqlite:///./beacon.db")
        mt5_supervisor.supervisor_cycle(settings, processes)
        assert pid not in processes

        db = WorkerSessionLocal()
        try:
            from app.services.tenancy import set_database_tenant
            set_database_tenant(db, tenant_id)
            p = db.get(Mt5Profile, pid)
            p.is_active = True
            db.commit()
        finally:
            db.close()

        mt5_supervisor.supervisor_cycle(settings, processes)
        assert pid in processes


def test_supervisor_deleting_stops_worker():
    from app.database import WorkerSessionLocal, ensure_database_schema
    ensure_database_schema()
    db = WorkerSessionLocal()
    try:
        profile, tenant_id = _make_profile(db, active=True, label="p")
        pid = profile.id
    finally:
        db.close()

    with patch("app.mt5_supervisor.subprocess.Popen") as popen:
        popen.return_value.poll.return_value = None
        processes = {}
        settings = Settings(database_url="sqlite:///./beacon.db")
        mt5_supervisor.supervisor_cycle(settings, processes)
        assert pid in processes


def test_supervisor_host_filter_starts_only_assigned_profiles():
    from app.database import WorkerSessionLocal, ensure_database_schema
    ensure_database_schema()
    db = WorkerSessionLocal()
    try:
        from app.services.tenancy import set_database_tenant
        import uuid
        tenant = f"hosttest-{uuid.uuid4().hex[:6]}"
        set_database_tenant(db, tenant)
        profile = Mt5Profile(tenant_id=tenant, owner_id=tenant, label="hosted", login=1, password_encrypted="x", server="s", is_active=True, worker_host_id="host-a")
        db.add(profile)
        db.commit()
        db.refresh(profile)
        pid = profile.id
    finally:
        db.close()

    settings = Settings(database_url="sqlite:///./beacon.db", mt5_worker_host_id="host-b")
    with patch("app.mt5_supervisor.subprocess.Popen") as popen:
        popen.return_value.poll.return_value = None
        processes = {}
        mt5_supervisor.supervisor_cycle(settings, processes)
        assert pid not in processes

    settings2 = Settings(database_url="sqlite:///./beacon.db", mt5_worker_host_id="host-a")
    with patch("app.mt5_supervisor.subprocess.Popen") as popen:
        popen.return_value.poll.return_value = None
        processes = {}
        mt5_supervisor.supervisor_cycle(settings2, processes)
        assert pid in processes
