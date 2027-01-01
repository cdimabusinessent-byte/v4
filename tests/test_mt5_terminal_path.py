from __future__ import annotations

import pytest

from app.config import Settings
from app.services.mt5_profiles import Mt5ProfileService, validate_mt5_terminal_path


def _service(machine_path: str) -> Mt5ProfileService:
    return Mt5ProfileService(Settings(database_url="sqlite:///:memory:", mt5_terminal_path=machine_path))


def test_profile_path_wins_over_the_machine_path_when_it_exists(tmp_path):
    machine = tmp_path / "machine" / "terminal64.exe"
    machine.parent.mkdir()
    machine.write_text("stub")
    stored = tmp_path / "tenant-folder" / "terminal64.exe"
    stored.parent.mkdir()
    stored.write_text("stub")

    assert _service(str(machine))._resolve_terminal_path(str(stored)) == str(stored)


def test_stored_profile_path_is_used_when_the_machine_path_is_missing(tmp_path):
    stored = tmp_path / "terminal64.exe"
    stored.write_text("stub")
    service = _service(str(tmp_path / "missing" / "terminal64.exe"))

    assert service._resolve_terminal_path(str(stored)) == str(stored)


def test_machine_path_is_reported_when_neither_path_exists(tmp_path):
    machine = tmp_path / "missing" / "terminal64.exe"
    service = _service(str(machine))

    assert service._resolve_terminal_path(str(tmp_path / "gone.exe")) == str(machine)


def test_validate_reports_a_missing_terminal_in_plain_words(tmp_path):
    with pytest.raises(RuntimeError, match="Install MetaTrader 5"):
        validate_mt5_terminal_path(str(tmp_path / "missing.exe"))


def test_validate_reports_an_empty_path(tmp_path):
    with pytest.raises(RuntimeError, match="MT5_TERMINAL_PATH"):
        validate_mt5_terminal_path("   ")


def test_validate_returns_an_existing_path(tmp_path):
    existing = tmp_path / "terminal64.exe"
    existing.write_text("stub")

    assert validate_mt5_terminal_path(str(existing)) == str(existing)
