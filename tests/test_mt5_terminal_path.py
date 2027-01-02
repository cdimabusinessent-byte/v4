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


def _hosted_service(tmp_path, machine_name="machine.exe"):
    machine = tmp_path / machine_name
    machine.write_text("stub") if not machine.exists() else None
    from app.config import Settings
    from app.services.mt5_profiles import Mt5ProfileService
    root = tmp_path / "MT5"
    root.mkdir(exist_ok=True)
    return Mt5ProfileService(
        Settings(database_url="sqlite:///:memory:", mt5_terminal_path=str(machine), saas_multi_tenant=True, mt5_terminal_root=str(root))
    ), machine, root


def test_hosted_mode_profile_path_wins_over_machine_path(tmp_path):
    machine = tmp_path / "machine.exe"
    machine.write_text("stub")
    stored = tmp_path / "tenant" / "terminal64.exe"
    stored.parent.mkdir()
    stored.write_text("stub")
    from app.config import Settings
    from app.services.mt5_profiles import Mt5ProfileService
    service = Mt5ProfileService(Settings(database_url="sqlite:///:memory:", mt5_terminal_path=str(machine), saas_multi_tenant=True))
    assert service._resolve_terminal_path(str(stored)) == str(stored)


def test_legacy_mode_machine_path_still_wins(tmp_path):
    machine = tmp_path / "machine.exe"
    machine.write_text("stub")
    from app.config import Settings
    from app.services.mt5_profiles import Mt5ProfileService
    service = Mt5ProfileService(Settings(database_url="sqlite:///:memory:", mt5_terminal_path=str(machine)))
    assert service._resolve_terminal_path(str(tmp_path / "gone.exe")) == str(machine)


def test_hosted_missing_profile_path_fails_closed(tmp_path):
    service, machine, root = _hosted_service(tmp_path)
    import pytest
    with pytest.raises(RuntimeError):
        service._resolve_terminal_path(None)


def test_path_outside_terminal_root_is_refused(tmp_path):
    service, machine, root = _hosted_service(tmp_path)
    outside = tmp_path / "outside.exe"
    outside.write_text("stub")
    import pytest
    with pytest.raises(ValueError):
        service._resolve_terminal_path(str(outside))


def test_hosted_builds_path_from_terminal_root(tmp_path):
    root = tmp_path / "MT5"
    root.mkdir()
    tenant_dir = root / "tenant-1" / "profile-7"
    tenant_dir.mkdir(parents=True)
    exe = tenant_dir / "terminal64.exe"
    exe.write_text("stub")
    from app.config import Settings
    from app.services.mt5_profiles import Mt5ProfileService
    service = Mt5ProfileService(Settings(database_url="sqlite:///:memory:", saas_multi_tenant=True, mt5_terminal_root=str(root)))
    assert service._resolve_terminal_path(None, tenant_id="tenant-1", profile_id=7) == str(exe)


def test_validate_refuses_path_outside_root(tmp_path):
    from app.services.mt5_profiles import validate_mt5_terminal_path
    outside = tmp_path / "outside.exe"
    outside.write_text("stub")
    root = tmp_path / "root"
    root.mkdir()
    import pytest
    with pytest.raises(RuntimeError):
        validate_mt5_terminal_path(str(outside), terminal_root=str(root))
