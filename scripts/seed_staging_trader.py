"""Seed a staging database with one TRADER tenant and user.

Run after `alembic upgrade head`:

    DATABASE_URL=... python scripts/seed_staging_trader.py

The password is printed once. Set STAGING_TRADER_PASSWORD to choose it.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import AppUser, TenantEntitlement
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan, seed_plans

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./beacon.db")
EMAIL = os.environ.get("STAGING_TRADER_EMAIL", "trader-staging@example.com")
PASSWORD = os.environ.get("STAGING_TRADER_PASSWORD", "correct-horse-battery-staple")
DISPLAY_NAME = os.environ.get("STAGING_TRADER_NAME", "Staging Trader")

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

with SessionLocal() as db:
    seed_plans(db)
    db.commit()

    existing = db.scalar(select(AppUser).where(AppUser.email == EMAIL))
    if existing is None:
        MobileAuthService().register_user(
            db,
            MobileAuthRegisterRequest(
                email=EMAIL,
                password=PASSWORD,
                display_name=DISPLAY_NAME,
                device_name="staging-seed",
            ),
        )
        db.commit()
        user = db.scalar(select(AppUser).where(AppUser.email == EMAIL))
        assert user is not None
        apply_plan(db, user.tenant_id, "TRADER")
        db.commit()
        print(f"Created TRADER user: {EMAIL}")
    else:
        user = existing
        apply_plan(db, user.tenant_id, "TRADER")
        db.commit()
        print(f"Updated existing user to TRADER: {EMAIL}")

    entitlement = db.get(TenantEntitlement, user.tenant_id)
    print(f"Tenant: {user.tenant_id}")
    print(f"Plan: {entitlement.plan_code if entitlement else 'unknown'}")
    print(f"Password: {PASSWORD}")
    print("Store these in your secret manager. Do not commit them.")
