from __future__ import annotations

import app.config
import app.models
from app.config import Settings


def test_live_modules_are_the_packages():
    assert app.config.__file__.replace(chr(92), "/").endswith("app/config/__init__.py")
    assert app.models.__file__.replace(chr(92), "/").endswith("app/models/__init__.py")


def test_dead_duplicate_files_are_gone():
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent / "app"
    assert not (root / "config.py").exists()
    assert not (root / "models.py").exists()


def test_settings_has_no_duplicate_field_names():
    fields = list(Settings.model_fields)
    assert len(fields) == len(set(fields))
    # The dead dummy nested-settings classes must not come back.
    for name in ("DatabaseSettings", "SaaSSettings", "RiskSettings", "MT5Settings"):
        assert not hasattr(app.config, name), name
