"""Supervisor that starts one MT5 worker per active profile.

Run this on the Windows host that owns the MetaTrader terminals. It keeps
one worker process alive for every MT5 profile in the database.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import threading
import time
from uuid import uuid4

from app.config import get_settings
from app.database import WorkerSessionLocal, ensure_database_schema
from app.models import Mt5Profile


def _running(proc: subprocess.Popen | None) -> bool:
    return proc is not None and proc.poll() is None


# Guard so only one background provisioning pass runs at a time.
_provisioning_lock = threading.Lock()
_provisioning_thread: threading.Thread | None = None


def active_profiles(settings=None) -> list[Mt5Profile]:
    """Return the active profiles this supervisor should manage."""
    if settings is None:
        settings = get_settings()
    ensure_database_schema()
    db = WorkerSessionLocal()
    try:
        query = db.query(Mt5Profile).filter(Mt5Profile.is_active.is_(True))
        host_id = (getattr(settings, "mt5_worker_host_id", "") or "").strip()
        rows = query.all()
        if host_id:
            # Strict: only profiles explicitly assigned to this host run here.
            # Unassigned profiles (None) do not run on any configured host.
            rows = [p for p in rows if getattr(p, "worker_host_id", None) == host_id]
        return rows
    finally:
        db.close()


def _run_provisioning_pass(settings) -> None:
    """Background pass: provision terminal folders for all profiles on this host."""
    try:
        from app.database import WorkerSessionLocal, ensure_database_schema
        from app.models import Mt5Profile
        from app.services.mt5_terminal_provisioning import provision_terminal

        ensure_database_schema()
        db = WorkerSessionLocal()
        try:
            host_id = (getattr(settings, "mt5_worker_host_id", "") or "").strip()
            profiles = db.query(Mt5Profile).all()
            if host_id:
                profiles = [p for p in profiles if getattr(p, "worker_host_id", None) == host_id]
        finally:
            db.close()
        for profile in profiles:
            try:
                prov = provision_terminal(settings, profile.tenant_id, profile.id)
                if prov.get("status") not in {"already", "provisioned", "skipped"}:
                    print(f"Provisioning failed for profile {profile.id}: {prov.get('reason')}")
            except Exception as exc:
                print(f"Provisioning error for profile {profile.id}: {exc}")
    except Exception as exc:
        print(f"Provisioning pass failed: {exc}")


def supervisor_cycle(settings, processes: dict[int, subprocess.Popen]) -> dict[int, subprocess.Popen]:
    """Run one supervisor pass. Returns the updated process map."""
    db = WorkerSessionLocal()
    try:
        profiles = db.query(Mt5Profile).filter(Mt5Profile.is_active.is_(True)).all()
        host_id = (getattr(settings, "mt5_worker_host_id", "") or "").strip()
        if host_id:
            profiles = [p for p in profiles if getattr(p, "worker_host_id", None) == host_id]
    finally:
        db.close()

    # Auto-provision terminal folders for ALL profiles on this host (active and
    # inactive) in a background thread, so a copy of a large template cannot
    # block worker starts. Idempotent; never overwrites an existing
    # terminal64.exe. Failures are logged only.
    global _provisioning_thread
    try:
        _auto = bool(getattr(settings, "mt5_terminal_auto_provision", True))
        if _auto:
            with _provisioning_lock:
                if _provisioning_thread is None or not _provisioning_thread.is_alive():
                    _provisioning_thread = threading.Thread(
                        target=_run_provisioning_pass,
                        args=(settings,),
                        daemon=True,
                        name="mt5-provisioning",
                    )
                    _provisioning_thread.start()
    except Exception:
        pass

    active_ids = {p.id for p in profiles}
    # Stop workers for removed or deactivated profiles.
    for profile_id in list(processes):
        if profile_id not in active_ids:
            proc = processes.pop(profile_id)
            if _running(proc):
                proc.terminate()

    # Start workers for active profiles only.
    for profile in profiles:
        proc = processes.get(profile.id)
        if not _running(proc):
            cmd = [
                sys.executable,
                "-m",
                "app.mt5_worker",
                "--tenant-id",
                profile.tenant_id,
                "--profile-id",
                str(profile.id),
            ]
            processes[profile.id] = subprocess.Popen(cmd)
            print(f"Started worker for profile {profile.id} (tenant {profile.tenant_id})")
    return processes


def main() -> None:
    parser = argparse.ArgumentParser(description="Supervise MT5 worker processes.")
    parser.add_argument("--poll-seconds", type=int, default=30)
    parser.add_argument("--once", action="store_true", help="Run one supervisor cycle and exit.")
    args = parser.parse_args()

    settings = get_settings()
    ensure_database_schema()

    processes: dict[int, subprocess.Popen] = {}
    if args.once:
        supervisor_cycle(settings, processes)
        return

    while True:
        supervisor_cycle(settings, processes)
        time.sleep(max(5, args.poll_seconds))


if __name__ == "__main__":
    main()
