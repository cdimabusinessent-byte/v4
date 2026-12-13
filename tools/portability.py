"""Operator commands for backups, restores and health checks.

Run from the project root:

    python -m tools.portability backup --destination backups/beacon.dump
    python -m tools.portability restore --backup backups/beacon.dump --database-url postgresql://...
    python -m tools.portability health --url http://127.0.0.1:7860
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import get_settings  # noqa: E402
from app.services.operations import OperationsService  # noqa: E402


def _database_url(explicit: str | None) -> str:
    return explicit or get_settings().database_url


def _is_postgres(database_url: str) -> bool:
    return database_url.lower().startswith(("postgresql://", "postgresql+psycopg://"))


def _sqlite_path(database_url: str) -> Path:
    tail = database_url.split("///", 1)[-1]
    return Path(tail).expanduser().resolve()


def command_backup(args: argparse.Namespace) -> int:
    destination = Path(args.destination).resolve()
    database_url = _database_url(args.database_url)
    if _is_postgres(database_url):
        result = OperationsService.backup_and_verify_postgres(database_url, destination)
    else:
        result = OperationsService.backup_and_verify_sqlite(_sqlite_path(database_url), destination)
    print(json.dumps({"engine": "postgresql" if _is_postgres(database_url) else "sqlite", **result}, indent=2))
    return 0


def command_restore(args: argparse.Namespace) -> int:
    backup = Path(args.backup).resolve()
    database_url = _database_url(args.database_url)
    if not _is_postgres(database_url):
        raise SystemExit(
            "Restore refused: only PostgreSQL targets are supported. "
            "Keep the current SQLite file and start a new database instead."
        )
    if OperationsService._postgres_snapshot(database_url)["tables"]:
        raise SystemExit("Restore refused: the target database is not empty.")
    result = OperationsService.restore_postgres(database_url, backup)
    print(json.dumps(result, indent=2))
    return 0


def command_health(args: argparse.Namespace) -> int:
    url = args.url.rstrip("/") + "/health"
    try:
        with urllib.request.urlopen(url, timeout=args.timeout) as response:
            body = response.read().decode(errors="replace")
            print(json.dumps({"url": url, "status": response.status, "body": body}))
            return 0 if response.status == 200 else 1
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(json.dumps({"url": url, "status": "unreachable", "error": str(exc)}))
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Beacon portability commands.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    backup = subparsers.add_parser("backup", help="Write and verify a backup.")
    backup.add_argument("--destination", required=True)
    backup.add_argument("--database-url", default=None)
    backup.set_defaults(handler=command_backup)

    restore = subparsers.add_parser("restore", help="Restore a backup into an empty database.")
    restore.add_argument("--backup", required=True)
    restore.add_argument("--database-url", required=True)
    restore.set_defaults(handler=command_restore)

    health = subparsers.add_parser("health", help="Check the /health route.")
    health.add_argument("--url", default="http://127.0.0.1:7860")
    health.add_argument("--timeout", type=float, default=10.0)
    health.set_defaults(handler=command_health)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
