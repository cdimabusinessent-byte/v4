"""Bounded wait and stuck-session reporting for the shared MT5 session.

A hung terminal keeps its worker thread, so the plain lock could block every
later read for ever. These tests prove that a waiting read fails in bounded
time, that a later read works once the session is free, and that a long-held
session is reported as stuck.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from app.services import mt5 as mt5_module
from app.services.mt5 import (
    MT5_SESSION_STUCK_SECONDS,
    Mt5SessionBusyError,
    Mt5TradingClient,
    mt5_session_state,
    reset_mt5_session_state,
)


def client_for(*, timeout: float = 0.1, lock_timeout: float = 0.3) -> Mt5TradingClient:
    return Mt5TradingClient(
        SimpleNamespace(
            mt5_terminal_path="C:/Program Files/MetaTrader 5/terminal64.exe",
            mt5_login=0,
            mt5_password="",
            mt5_server="",
            mt5_operation_timeout_seconds=timeout,
            mt5_session_lock_timeout_seconds=lock_timeout,
        )
    )


class FakeLib:
    def __init__(self) -> None:
        self.initialized = 0
        self.shutdowns = 0

    def initialize(self, **kwargs: object) -> bool:
        self.initialized += 1
        return True

    def shutdown(self) -> None:
        self.shutdowns += 1

    def last_error(self) -> tuple[int, str]:
        return (0, "ok")


@pytest.fixture(autouse=True)
def clean_session_state():
    reset_mt5_session_state()
    yield
    reset_mt5_session_state()


def test_a_waiting_read_fails_instead_of_blocking(monkeypatch: pytest.MonkeyPatch) -> None:
    held = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with mt5_module._MT5_OPERATION_LOCK:
            held.set()
            release.wait(10)

    holder_thread = threading.Thread(target=holder, name="hung-mt5-read")
    holder_thread.start()
    assert held.wait(5)

    fake = FakeLib()
    monkeypatch.setattr(mt5_module, "mt5", fake)
    client = client_for(lock_timeout=0.3)

    started = time.monotonic()
    try:
        with pytest.raises(Mt5SessionBusyError) as caught:
            client._execute_with_connection(lambda lib: None)
        elapsed = time.monotonic() - started
    finally:
        release.set()
        holder_thread.join(5)

    assert elapsed < 3.0
    assert "busy" in str(caught.value).lower()
    # The waiting read never opened a session of its own.
    assert fake.initialized == 0


def test_a_session_that_is_free_again_can_be_used(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeLib()
    monkeypatch.setattr(mt5_module, "mt5", fake)
    client = client_for(lock_timeout=0.3)

    assert client._execute_with_connection(lambda lib: "ok") == "ok"
    assert fake.initialized == 1
    assert fake.shutdowns == 1
    assert mt5_session_state()["busy"] is False
    assert mt5_session_state()["age_seconds"] is None

    # A held session fails, then works again after it is released.
    held = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with mt5_module._MT5_OPERATION_LOCK:
            held.set()
            release.wait(10)

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(5)
    try:
        with pytest.raises(Mt5SessionBusyError):
            client._execute_with_connection(lambda lib: "blocked")
    finally:
        release.set()
        thread.join(5)

    assert client._execute_with_connection(lambda lib: "again") == "again"
    assert fake.initialized == 2


def test_a_long_held_session_is_reported_as_stuck() -> None:
    held = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with mt5_module._MT5_OPERATION_LOCK:
            held.set()
            release.wait(10)

    thread = threading.Thread(target=holder, name="stuck-mt5-read")
    thread.start()
    assert held.wait(5)
    try:
        mt5_module._session_started_at = time.monotonic() - (MT5_SESSION_STUCK_SECONDS + 30)
        mt5_module._session_thread = "stuck-mt5-read"
        state = mt5_session_state()
        assert state["busy"] is True
        assert state["stuck"] is True
        assert state["age_seconds"] >= MT5_SESSION_STUCK_SECONDS
        assert state["thread"] == "stuck-mt5-read"
    finally:
        release.set()
        thread.join(5)
        reset_mt5_session_state()

    assert mt5_session_state()["stuck"] is False


def test_the_lock_timeout_is_bounded() -> None:
    # Auto mode: half the operation timeout, between 0.5 and 30 seconds.
    assert client_for(timeout=0.1, lock_timeout=0).session_lock_timeout_seconds == 0.5
    assert client_for(timeout=80.0, lock_timeout=0).session_lock_timeout_seconds == 30.0
    assert client_for(timeout=5.0, lock_timeout=0).session_lock_timeout_seconds == 2.5
    assert client_for(timeout=5.0, lock_timeout=2.5).session_lock_timeout_seconds == 2.5
