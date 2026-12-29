"""Step 2 tests for the AI course progress table, model, RLS and delete path."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import AiCourseProgress, AppUser, Base, Tenant
from app.services.rls_manifest import RLS_TENANT_TABLES

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def add_user(db: Session, tenant_id: str, email: str) -> AppUser:
    if db.get(Tenant, tenant_id) is None:
        db.add(Tenant(id=tenant_id, name=tenant_id))
    user = AppUser(
        public_id=f"public-{email}",
        tenant_id=tenant_id,
        owner_id=f"owner-{email}",
        email=email,
        display_name=email.split("@")[0],
        password_hash="x",
    )
    db.add(user)
    db.flush()
    return user


def progress_for(user: AppUser, module_id: str = "forex_basics") -> AiCourseProgress:
    return AiCourseProgress(
        tenant_id=user.tenant_id,
        user_id=user.id,
        course_id="forex_foundations",
        module_id=module_id,
        status="in_progress",
        current_lesson_id="what_is_forex",
    )


def test_course_progress_is_in_metadata_and_rls_manifest() -> None:
    assert Base.metadata.tables.get("ai_course_progress") is not None
    assert "ai_course_progress" in RLS_TENANT_TABLES


def test_course_progress_is_tenant_and_user_scoped() -> None:
    db = make_db()
    user_a = add_user(db, "tenant-a", "a@example.com")
    user_b = add_user(db, "tenant-b", "b@example.com")
    db.add_all([progress_for(user_a), progress_for(user_b)])
    db.commit()

    rows_a = db.scalars(
        select(AiCourseProgress).where(
            AiCourseProgress.tenant_id == "tenant-a",
            AiCourseProgress.user_id == user_a.id,
        )
    ).all()
    rows_b = db.scalars(
        select(AiCourseProgress).where(
            AiCourseProgress.tenant_id == "tenant-b",
            AiCourseProgress.user_id == user_b.id,
        )
    ).all()
    assert [row.tenant_id for row in rows_a] == ["tenant-a"]
    assert [row.tenant_id for row in rows_b] == ["tenant-b"]
    assert db.scalars(
        select(AiCourseProgress).where(AiCourseProgress.tenant_id == "tenant-a")
    ).all() == rows_a

    db.add(progress_for(user_a))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_deleting_a_user_removes_course_progress() -> None:
    db = make_db()
    user = add_user(db, "tenant-a", "delete-me@example.com")
    db.add(progress_for(user))
    db.commit()
    assert db.scalars(select(AiCourseProgress)).all()

    db.delete(user)
    db.commit()
    assert db.scalars(select(AiCourseProgress)).all() == []


def test_migration_000063_upgrades_and_downgrades_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_course_progress.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261229_000063_ai_course_progress")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    assert "ai_course_progress" in set(inspect(engine).get_table_names())
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "20261229_000063_ai_course_progress"

    command.downgrade(config, "20261229_000062_mt5_profile_algo_trading")
    assert "ai_course_progress" not in set(inspect(engine).get_table_names())
    engine.dispose()
