from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.config import Settings
from app.services.mt5_terminal_provisioning import (
    is_provisioned,
    provision_terminal,
    terminal_folder_path,
)


def _template(tmp_path: Path) -> Path:
    t = tmp_path / "template"
    t.mkdir()
    (t / "terminal64.exe").write_text("stub")
    cfg = t / "config"
    cfg.mkdir()
    (cfg / "common.ini").write_text("[Experts]\nAllowLiveTrading=0\n", encoding="utf-8")
    (t / "data").mkdir()
    (t / "data" / "marker.txt").write_text("x", encoding="utf-8")
    return t


def _settings(tmp_path: Path, template: Path | None = None, root_name: str = "MT5") -> Settings:
    root = tmp_path / root_name
    root.mkdir(exist_ok=True)
    return Settings(
        database_url="sqlite:///:memory:",
        mt5_terminal_root=str(root),
        mt5_terminal_template=str(template) if template else "",
        mt5_terminal_auto_provision=True,
    )


def test_terminal_folder_path_uses_root_tenant_profile(tmp_path):
    s = _settings(tmp_path)
    p = terminal_folder_path(s, "tenant-1", 7)
    assert str(p).endswith("tenant-1\\profile-7") or str(p).endswith("tenant-1/profile-7")


def test_provision_copies_template_and_sets_common_ini(tmp_path):
    template = _template(tmp_path)
    s = _settings(tmp_path, template)
    result = provision_terminal(s, "t1", 1)
    assert result["status"] == "provisioned"
    folder = Path(result["folder"])
    assert (folder / "terminal64.exe").is_file()
    assert (folder / "data" / "marker.txt").is_file()
    ini = (folder / "config" / "common.ini").read_text(encoding="utf-8")
    assert "AllowLiveTrading=1" in ini
    assert is_provisioned(s, "t1", 1)


def test_provision_is_idempotent_and_does_not_overwrite(tmp_path):
    template = _template(tmp_path)
    s = _settings(tmp_path, template)
    first = provision_terminal(s, "t1", 2)
    assert first["status"] == "provisioned"
    exe = Path(first["path"])
    exe.write_text("MODIFIED")
    second = provision_terminal(s, "t1", 2)
    assert second["status"] == "already"
    assert exe.read_text() == "MODIFIED"


def test_provision_skipped_when_no_template(tmp_path):
    s = _settings(tmp_path, None)
    result = provision_terminal(s, "t1", 3)
    assert result["status"] == "skipped"


def test_provision_failed_when_template_missing(tmp_path):
    s = _settings(tmp_path, tmp_path / "nope")
    result = provision_terminal(s, "t1", 4)
    assert result["status"] == "failed"


def test_provision_failed_when_template_has_no_exe(tmp_path):
    bad = tmp_path / "badtemplate"
    bad.mkdir()
    s = _settings(tmp_path, bad)
    result = provision_terminal(s, "t1", 5)
    assert result["status"] == "failed"


def test_common_ini_created_when_missing(tmp_path):
    template = tmp_path / "template2"
    template.mkdir()
    (template / "terminal64.exe").write_text("stub")
    # no config/common.ini
    s = _settings(tmp_path, template, root_name="MT5b")
    result = provision_terminal(s, "t2", 6)
    assert result["status"] == "provisioned"
    ini = (Path(result["folder"]) / "config" / "common.ini").read_text(encoding="utf-8")
    assert "[Experts]" in ini
    assert "AllowLiveTrading=1" in ini


def test_provision_merges_allow_live_trading_into_existing_section(tmp_path):
    template = _template(tmp_path)
    # template already has [Experts] AllowLiveTrading=0
    s = _settings(tmp_path, template, root_name="MT5c")
    result = provision_terminal(s, "t3", 7)
    ini = (Path(result["folder"]) / "config" / "common.ini").read_text(encoding="utf-8")
    assert "AllowLiveTrading=1" in ini
    assert "AllowLiveTrading=0" not in ini


def test_terminal_folder_path_raises_when_no_root(tmp_path):
    s = Settings(database_url="sqlite:///:memory:", mt5_terminal_root="")
    with pytest.raises(RuntimeError):
        terminal_folder_path(s, "t", 1)
