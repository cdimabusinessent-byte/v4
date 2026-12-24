"""Local management interface for the Beacon Windows host.

Run this on the desktop that owns the MetaTrader terminals:
    python -m app.desktop_connector

It opens a small local web page where you can see each MT5 profile and
start or stop its worker. It keeps a worker running for every profile and
restarts crashed workers with backoff.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
import uvicorn

from app.config import get_settings
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import WorkerSessionLocal, ensure_database_schema
from app.models import Mt5Profile

MAX_RESTARTS = 5


@dataclass
class WorkerState:
    process: subprocess.Popen | None = None
    restarts: int = 0
    last_exit_code: int | None = None
    next_retry_at: float = 0.0
    crashed: bool = False


workers: Dict[int, WorkerState] = {}
lock = threading.Lock()
_connector_session_factory = None


def _load_env_file() -> None:
    root = Path(__file__).resolve().parents[1]
    for name in (".env", ".env.local", ".env.deploy"):
        path = root / name
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def _running(profile_id: int) -> bool:
    with lock:
        state = workers.get(profile_id)
        return state is not None and state.process is not None and state.process.poll() is None


def _profile_by_id(profile_id: int):
    for profile in _profiles():
        if profile.id == profile_id:
            return profile
    return None


def _status_text(profile_id: int) -> str:
    profile = _profile_by_id(profile_id)
    if profile is None or not profile.is_active:
        return "Not started"
    with lock:
        state = workers.get(profile_id)
    if state is None:
        return "Stopped"
    if state.crashed:
        return f"Crashed (exit {state.last_exit_code})"
    if state.process is not None and state.process.poll() is None:
        return "Running"
    if state.next_retry_at > time.time():
        return f"Backoff (retry in {int(state.next_retry_at - time.time())}s)"
    return "Stopped"


def _connector_session():
    global _connector_session_factory
    if _connector_session_factory is None:
        url = os.environ.get("MIGRATION_DATABASE_URL") or os.environ.get("DATABASE_URL")
        engine = create_engine(url)
        _connector_session_factory = sessionmaker(bind=engine)
    return _connector_session_factory()


def _profiles():
    db = _connector_session()
    try:
        return db.query(Mt5Profile).all()
    finally:
        db.close()


def _start_worker(profile: Mt5Profile, reset: bool = False) -> None:
    if not profile.is_active:
        return
    with lock:
        state = workers.get(profile.id)
        if state is None:
            state = WorkerState()
            workers[profile.id] = state
        if reset:
            if state.process is not None and state.process.poll() is None:
                state.process.terminate()
            state.process = None
            state.restarts = 0
            state.crashed = False
            state.last_exit_code = None
            state.next_retry_at = 0.0
        if state.crashed:
            return
        if state.process is not None and state.process.poll() is None:
            return
        if state.process is not None and state.process.poll() is not None:
            state.restarts += 1
            state.last_exit_code = state.process.returncode
            if state.restarts >= MAX_RESTARTS:
                state.crashed = True
                return
            backoff = min(300, 10 * (2 ** (state.restarts - 1)))
            state.next_retry_at = time.time() + backoff
            if time.time() < state.next_retry_at:
                return
        cmd = [
            sys.executable,
            "-m",
            "app.mt5_worker",
            "--tenant-id",
            profile.tenant_id,
            "--profile-id",
            str(profile.id),
        ]
        state.process = subprocess.Popen(cmd)
        state.next_retry_at = 0.0


def _stop_worker(profile_id: int) -> None:
    with lock:
        state = workers.pop(profile_id, None)
    if state is not None and state.process is not None and state.process.poll() is None:
        state.process.terminate()
        try:
            state.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            state.process.kill()


def _supervisor_loop() -> None:
    while True:
        try:
            profiles = _profiles()
            active_ids = {p.id for p in profiles if p.is_active}
            with lock:
                for profile_id in list(workers):
                    if profile_id not in active_ids:
                        state = workers.pop(profile_id)
                        if state.process is not None and state.process.poll() is None:
                            state.process.terminate()
            for profile in profiles:
                if profile.is_active:
                    _start_worker(profile)
        except Exception:
            pass
        time.sleep(10)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    thread = threading.Thread(target=_supervisor_loop, daemon=True)
    thread.start()
    yield


app = FastAPI(title="Beacon Desktop Connector", lifespan=_lifespan)


@app.get("/", response_class=HTMLResponse)
def home():
    rows = []
    for p in _profiles():
        status = _status_text(p.id)
        rows.append(
            f"<tr><td>{p.id}</td><td>{p.tenant_id}</td><td>{p.label or ''}</td>"
            f"<td>{status}</td>"
            f"<td><form method='post' action='/start/{p.id}' style='display:inline'><button>Start</button></form> "
            f"<form method='post' action='/stop/{p.id}' style='display:inline'><button>Stop</button></form></td></tr>"
        )
    return HTMLResponse(
        "<html><head><title>Beacon Desktop Connector</title>"
        "<meta http-equiv='refresh' content='5'></head><body>"
        "<h1>Beacon Desktop Connector</h1>"
        "<p>Workers start automatically. Crashed workers use backoff and stop after 5 failures.</p>"
        "<table border='1' cellpadding='6'><tr><th>Profile</th><th>Tenant</th><th>Label</th><th>Status</th><th>Actions</th></tr>"
        + "".join(rows)
        + "</table></body></html>"
    )


@app.post("/start/{profile_id}")
def start(profile_id: int):
    db = _connector_session()
    try:
        profile = db.query(Mt5Profile).filter(Mt5Profile.id == profile_id).first()
    finally:
        db.close()
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found.")
    if not profile.is_active:
        return {"status": "profile is not active"}
    _start_worker(profile, reset=True)
    return {"status": "started"}


@app.post("/stop/{profile_id}")
def stop(profile_id: int):
    _stop_worker(profile_id)
    return {"status": "stopped"}


def main() -> None:
    _load_env_file()
    parser = argparse.ArgumentParser(description="Beacon desktop connector.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    get_settings()
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
