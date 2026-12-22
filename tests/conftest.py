from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import sessionmaker
from testcontainers.postgres import PostgresContainer

PROJECT_ROOT = Path(__file__).resolve().parents[1]

MIGRATOR_ROLE = "beacon_migrator"
APP_ROLE = "beacon_app"
MIGRATOR_PASSWORD = "beacon_migrator_test_password"
APP_PASSWORD = "beacon_app_test_password"


def _database_name(url: URL) -> str:
    if not url.database:
        raise RuntimeError("The PostgreSQL test URL must include a database name.")
    return url.database


def _psycopg_url(url: URL) -> URL:
    """Use the installed psycopg v3 driver for bare postgresql:// URLs."""
    if url.drivername in {"postgresql", "postgres"}:
        return url.set(drivername="postgresql+psycopg")
    return url


def _quote_identifier(engine, identifier: str) -> str:
    return engine.dialect.identifier_preparer.quote(identifier)


def _provision_roles(admin_engine, database_name: str) -> None:
    """Create the production-like migrator/app roles before migrations run."""
    db_name = _quote_identifier(admin_engine, database_name)

    with admin_engine.begin() as conn:
        for role, password, bypass in (
            (MIGRATOR_ROLE, MIGRATOR_PASSWORD, "BYPASSRLS"),
            (APP_ROLE, APP_PASSWORD, "NOBYPASSRLS"),
        ):
            exists = conn.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role}
            ).scalar()
            action = "ALTER ROLE" if exists else "CREATE ROLE"
            conn.exec_driver_sql(
                f"{action} {role} WITH LOGIN PASSWORD '{password}' {bypass}"
            )

        conn.exec_driver_sql(f"GRANT CONNECT ON DATABASE {db_name} TO {MIGRATOR_ROLE}")
        conn.exec_driver_sql(f"GRANT CONNECT ON DATABASE {db_name} TO {APP_ROLE}")
        conn.exec_driver_sql(f"GRANT USAGE, CREATE ON SCHEMA public TO {MIGRATOR_ROLE}")
        conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
        conn.exec_driver_sql(f"REVOKE CREATE ON SCHEMA public FROM {APP_ROLE}")

        # Objects created later by Alembic must remain usable by the app role.
        conn.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {MIGRATOR_ROLE} IN SCHEMA public "
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
        )
        conn.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {MIGRATOR_ROLE} IN SCHEMA public "
            f"GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE}"
        )


def _grant_existing_objects(admin_engine) -> None:
    with admin_engine.begin() as conn:
        conn.exec_driver_sql(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"
        )
        conn.exec_driver_sql(
            f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}"
        )


@pytest.fixture(scope="session")
def postgres_container():
    """Start a PostgreSQL container (or use BEACON_TEST_POSTGRES_URL)."""
    external_url = os.environ.get("BEACON_TEST_POSTGRES_URL")
    if external_url:
        yield external_url
        return

    container = PostgresContainer(
        "postgres:16-alpine",
        username="test",
        password="test",
        dbname="test",
        driver="psycopg",
    )
    container.start()
    try:
        yield container.get_connection_url()
    finally:
        container.stop()


@pytest.fixture(scope="session")
def postgres_admin_url(postgres_container) -> URL:
    if isinstance(postgres_container, str):
        return _psycopg_url(make_url(postgres_container))
    return _psycopg_url(make_url(postgres_container.get_connection_url()))


@pytest.fixture(scope="session")
def postgres_admin_engine(postgres_admin_url):
    engine = create_engine(postgres_admin_url, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def postgres_engine(postgres_admin_engine, postgres_admin_url):
    """Migrate as beacon_migrator, then expose an engine bound to beacon_app."""
    database_name = _database_name(postgres_admin_url)
    _provision_roles(postgres_admin_engine, database_name)

    migrator_url = postgres_admin_url.set(
        username=MIGRATOR_ROLE, password=MIGRATOR_PASSWORD
    )
    migrator_engine = create_engine(migrator_url, pool_pre_ping=True)
    try:
        alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
        alembic_cfg.set_main_option(
            "sqlalchemy.url", migrator_url.render_as_string(hide_password=False)
        )
        command.upgrade(alembic_cfg, "head")
        _grant_existing_objects(postgres_admin_engine)
    finally:
        migrator_engine.dispose()

    app_url = postgres_admin_url.set(username=APP_ROLE, password=APP_PASSWORD)
    engine = create_engine(app_url, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="function")
def postgres_db(postgres_engine, postgres_admin_engine):
    """Fresh app-role session per test; tables are truncated by the superuser."""
    with postgres_admin_engine.begin() as conn:
        tables = conn.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
            )
        ).scalars().all()
        if tables:
            quoted = ", ".join(
                _quote_identifier(postgres_admin_engine, table) for table in tables
            )
            conn.exec_driver_sql(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE")

    SessionLocal = sessionmaker(
        bind=postgres_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


@pytest.fixture(scope="function")
def postgres_session(postgres_db):
    """Alias for postgres_db for clarity."""
    yield postgres_db


@pytest.fixture(autouse=True)
def _reset_news_bias_cache():
    try:
        from app.services.news_bias import _CACHED_BIAS, _CACHED_TAGS
        _CACHED_BIAS.clear()
        _CACHED_TAGS.clear()
    except Exception:
        pass
    yield
    try:
        from app.services.news_bias import _CACHED_BIAS, _CACHED_TAGS
        _CACHED_BIAS.clear()
        _CACHED_TAGS.clear()
    except Exception:
        pass


def pytest_configure(config):
    """Register custom markers."""
    config.addinivalue_line(
        "markers", "postgres: marks tests that require PostgreSQL container"
    )


# Allow running without Docker by skipping postgres tests if no Docker available.
def pytest_collection_modifyitems(config, items):
    if not os.environ.get("RUN_POSTGRES_TESTS"):
        skip_postgres = pytest.mark.skip(
            reason="PostgreSQL tests require Docker (set RUN_POSTGRES_TESTS=1)"
        )
        for item in items:
            if "postgres" in item.keywords:
                item.add_marker(skip_postgres)
