"""Supervisor that starts one MT5 worker per active profile.

Run this on the Windows host that owns the MetaTrader terminals. It keeps
one worker process alive for every MT5 profile in the database.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from uuid import uuid4

from app.config import get_settings
from app.database import WorkerSessionLocal, ensure_database_schema
from app.models import Mt5Profile


def _running(proc: subprocess.Popen | None) -> bool:
    return proc is not None and proc.poll() is None


def main() -> None:
    parser = argparse.ArgumentParser(description="Supervise MT5 worker processes.")
    parser.add_argument("--poll-seconds", type=int, default=30)
    args = parser.parse_args()

    settings = get_settings()
    ensure_database_schema()

    processes: dict[int, subprocess.Popen] = {}
    while True:
        db = WorkerSessionLocal()
        try:
            profiles = db.query(Mt5Profile).all()
        finally:
            db.close()

        active_ids = {p.id for p in profiles}
        # Stop workers for removed profiles.
        for profile_id in list(processes):
            if profile_id not in active_ids:
                proc = processes.pop(profile_id)
                if _running(proc):
                    proc.terminate()

        # Start workers for new profiles.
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

        time.sleep(max(5, args.poll_seconds))


if __name__ == "__main__":
    main()
