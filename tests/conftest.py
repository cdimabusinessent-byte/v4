from __future__ import annotations

import os
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from testcontainers.postgres import PostgresContainer


@pytest.fixture(scope="session")
def postgres_container():
    """Spin up a PostgreSQL container for the test session."""
    container = PostgresContainer(
        "postgres:16-alpine",
        username="test",
        password="test",
        dbname="test",
    )
    container.start()
    # Wait for container to be ready
    import time
    time.sleep(3)  # Give PostgreSQL time to fully start
    # Debug: print connection info
    url = container.get_connection_url()
    print(f"\n=== PostgreSQL Container Debug ===")
    print(f"Container URL: {url}")
    print(f"Container host IP: {container.get_container_host_ip()}")
    print(f"Container port: {container.get_exposed_port(5432)}")
    print(f"=== End Debug ===\n")
    yield container
    container.stop()


@pytest.fixture(scope="session")
def postgres_engine(postgres_container):
    """Create a SQLAlchemy engine connected to the test PostgreSQL."""
    url = postgres_container.get_connection_url()
    # Try psycopg3 first (psycopg v3), fall back to psycopg2
    if url.startswith("postgresql+psycopg2://"):
        url = url.replace("postgresql+psycopg2://", "postgresql+psycopg://", 1)
    print(f"Connecting to PostgreSQL: {url}")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture(scope="function")
def postgres_db(postgres_engine):
    """Create a fresh database session for each test, running Alembic migrations."""
    from alembic.config import Config
    from alembic import command
    from app.models import Base

    # Run Alembic migrations
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", str(postgres_engine.url))
    command.upgrade(alembic_cfg, "head")

    # Create session
    SessionLocal = sessionmaker(bind=postgres_engine, autocommit=False, autoflush=False)
    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()
        # Rollback any pending transactions
        postgres_engine.rollback()


@pytest.fixture(scope="function")
def postgres_session(postgres_db):
    """Alias for postgres_db for clarity."""
    yield postgres_db


def pytest_configure(config):
    """Register custom markers."""
    config.addinivalue_line("markers", "postgres: marks tests that require PostgreSQL container")


# Allow running without Docker by skipping postgres tests if no Docker available
def pytest_collection_modifyitems(config, items):
    if not os.environ.get("RUN_POSTGRES_TESTS"):
        skip_postgres = pytest.mark.skip(reason="PostgreSQL tests require Docker (set RUN_POSTGRES_TESTS=1)")
        for item in items:
            if "postgres" in item.keywords:
                item.add_marker(skip_postgres)