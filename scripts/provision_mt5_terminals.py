"""Provision per-profile MT5 terminal folders on this Windows host.

Usage:
    python scripts/provision_mt5_terminals.py
    python scripts/provision_mt5_terminals.py --tenant-id <tenant> --profile-id <id>

Reads MT5_TERMINAL_ROOT and MT5_TERMINAL_TEMPLATE from .env / environment.
Provisions every active profile assigned to this host (MT5_WORKER_HOST_ID)
that does not yet have a terminal64.exe. Never overwrites an existing folder.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import get_settings  # noqa: E402
from app.services.mt5_terminal_provisioning import (  # noqa: E402
    provision_terminal,
    provision_all_for_host,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision per-profile MT5 terminal folders.")
    parser.add_argument("--tenant-id", help="Provision only this tenant's profile.")
    parser.add_argument("--profile-id", type=int, help="Provision only this profile id.")
    args = parser.parse_args()

    settings = get_settings()

    if args.tenant_id and args.profile_id:
        result = provision_terminal(settings, args.tenant_id, args.profile_id)
        print(f"profile {args.profile_id} (tenant {args.tenant_id}): {result}")
        return 0 if result.get("status") in {"already", "provisioned", "skipped"} else 1

    results = provision_all_for_host(settings)
    if not results:
        print("No active profiles assigned to this host.")
        return 0
    failed = 0
    for result in results:
        print(f"profile {result.get('profile_id')} (tenant {result.get('tenant_id')}): {result.get('status')} {result.get('reason', '')}".rstrip())
        if result.get("status") == "failed":
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
